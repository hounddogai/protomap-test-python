"""Warehouse credit variances: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.schedule.budget_milestone import budget_milestone_weight
from acme_data.domains.costops.budget.schedule.budget_segment import BudgetSegment
from acme_data.domains.costops.idle_cluster.record_item.idle_cluster_allocation import (
    idle_cluster_allocation_weight,
)
from acme_data.domains.costops.idle_cluster.record_item.idle_cluster_record import IdleClusterRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditVarianceStatus(StrEnum):
    """Where a warehouse credit variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WarehouseCreditVariance:
    """The record of a warehouse credit variance and its current status."""

    code: str
    title: str
    accuracy: float
    partition: str
    attempts: int
    freshness_hours: int
    description: str
    bytes_scanned: int
    summary: str
    ratio: float
    status: WarehouseCreditVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditVarianceStatus) -> bool:
        match self.status:
            case WarehouseCreditVarianceStatus.NEW:
                return next_ == WarehouseCreditVarianceStatus.DONE or next_ == WarehouseCreditVarianceStatus.FAILED
            case WarehouseCreditVarianceStatus.QUEUED:
                match next_:
                    case WarehouseCreditVarianceStatus.DONE | WarehouseCreditVarianceStatus.FAILED:
                        return True
                return False
            case WarehouseCreditVarianceStatus.RUNNING:
                return next_ == WarehouseCreditVarianceStatus.DONE or next_ == WarehouseCreditVarianceStatus.FAILED
            case WarehouseCreditVarianceStatus.DONE:
                match next_:
                    case WarehouseCreditVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit variance'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.bytes_scanned), 2)

    def copy(self) -> WarehouseCreditVariance:
        return WarehouseCreditVariance(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            partition=self.partition,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            summary=self.summary,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_variance(code: str, title: str) -> WarehouseCreditVariance:
    """Starts a warehouse credit variance in status new."""
    return WarehouseCreditVariance(
        code=code,
        title=title,
        accuracy=0.0,
        partition="",
        attempts=0,
        freshness_hours=0,
        description="",
        bytes_scanned=0,
        summary="",
        ratio=0.0,
        status=WarehouseCreditVarianceStatus.NEW,
    )


class WarehouseCreditVarianceRule(Protocol):
    """A rule a warehouse credit variance must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditVariance) -> list[str]: ...


@dataclass
class WarehouseCreditVarianceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WarehouseCreditVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class WarehouseCreditVarianceRequiredPartitionRule:
    message: str

    def check(self, item: WarehouseCreditVariance) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditVariancePartitionLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditVariance) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditVarianceRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditVarianceValidator:
    """Runs every rule of a warehouse credit variance."""

    rules: list[WarehouseCreditVarianceRule]

    def validate(self, item: WarehouseCreditVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_variance_validator() -> WarehouseCreditVarianceValidator:
    return WarehouseCreditVarianceValidator(
        rules=[WarehouseCreditVarianceAllowedTitleRule(allowed=["capped", "global"]), WarehouseCreditVarianceRequiredPartitionRule(message="warehouse credit variance needs an entry"), WarehouseCreditVariancePartitionLengthRule(max_length=80), WarehouseCreditVarianceRequiredTitleRule(message="warehouse credit variance needs this field")],
    )


class WarehouseCreditVarianceStore(Protocol):
    """Keeps warehouse credit variances by code."""

    def find(self, code: str) -> WarehouseCreditVariance | None: ...

    def save(self, item: WarehouseCreditVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditVariance]: ...


@dataclass
class MemoryWarehouseCreditVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditVariance]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditVariance) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[WarehouseCreditVariance]:
        out: list[WarehouseCreditVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_variance_store() -> WarehouseCreditVarianceStore:
    return MemoryWarehouseCreditVarianceStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditVarianceStore
    entries: dict[str, WarehouseCreditVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditVariance]:
        return self.inner.list()


def new_cached_warehouse_credit_variance_store(
    inner: MemoryWarehouseCreditVarianceStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditVarianceStore:
    return CachedWarehouseCreditVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditVarianceQuery:
    """Selects warehouse credit variances. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditVariance]) -> list[WarehouseCreditVariance]:
        matched: list[WarehouseCreditVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_variances(
    store: WarehouseCreditVarianceStore,
    query: WarehouseCreditVarianceQuery,
) -> list[WarehouseCreditVariance]:
    return query.apply(store.list())


class WarehouseCreditVarianceStep(Protocol):
    """One step of the warehouse credit variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float: ...


@dataclass
class FlaggedWarehouseCreditVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWarehouseCreditVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WarehouseCreditVarianceFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TitleWarehouseCreditVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWarehouseCreditVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWarehouseCreditVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditVarianceEngine:
    """Runs the warehouse credit variance steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WarehouseCreditVariance) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_warehouse_credit_variance_engine(flags: Registry) -> WarehouseCreditVarianceEngine:
    return WarehouseCreditVarianceEngine(
        steps=[FlaggedWarehouseCreditVarianceAdjuster(flags=flags, flag="warehouse-credit-variance-tiered", percent=0.9), RoundingWarehouseCreditVarianceAdjuster(step=0.5), WarehouseCreditVarianceFreshnessHoursOffsetAdjuster(weight=0.34), TitleWarehouseCreditVarianceAdjuster(factors={"north": 1.05, "south": 0.92}), TieredWarehouseCreditVarianceAdjuster(bounds=[781.0, 2789.0, 4231.0], rates=[0.91, 1.17, 1.17]), PercentWarehouseCreditVarianceAdjuster(percent=-4.3)],
        trace=[],
        floor=0.9,
        ceiling=68567.7,
    )


@dataclass
class WarehouseCreditVarianceView:
    """How screens and exports show a warehouse credit variance."""

    code: str
    title: str
    accuracy_text: str
    partition: str
    attempts_text: str
    freshness_hours: str
    description: str
    bytes_scanned: str
    summary_text: str
    ratio: str
    status_label: str


def to_warehouse_credit_variance_view(item: WarehouseCreditVariance) -> WarehouseCreditVarianceView:
    return WarehouseCreditVarianceView(
        code=item.code,
        title=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        partition=item.partition,
        attempts_text=str(item.attempts),
        freshness_hours=str(item.freshness_hours),
        description=item.description,
        bytes_scanned=str(item.bytes_scanned),
        summary_text=item.summary,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_variance_views(items: list[WarehouseCreditVariance]) -> list[WarehouseCreditVarianceView]:
    views: list[WarehouseCreditVarianceView] = []
    for item in items:
        views.append(to_warehouse_credit_variance_view(item))
    return views


def sum_warehouse_credit_variance_view(view: WarehouseCreditVarianceView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_attempts = int(view.attempts_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_accuracy + float(parsed_attempts) + float(parsed_freshness_hours)


@dataclass
class WarehouseCreditVarianceReport:
    """Totals of warehouse credit variances by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_warehouse_credit_variance_report(
    title: str,
    items: list[WarehouseCreditVariance],
    clock: Clock,
) -> WarehouseCreditVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditVarianceWorkflow:
    """Moves warehouse credit variances through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditVarianceStore
    validator: WarehouseCreditVarianceValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditVarianceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditVarianceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit variance {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_warehouse_credit_variance_workflow(
    store: WarehouseCreditVarianceStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditVarianceWorkflow:
    return WarehouseCreditVarianceWorkflow(
        store=store,
        validator=default_warehouse_credit_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_variance_engine(flags),
    )


def warehouse_credit_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19347.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19347.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_warehouse_credit_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_budget_segments_for_variance(items: list[BudgetSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_warehouse_credit_variances_from_segment(items: list[BudgetSegment]) -> list[WarehouseCreditVariance]:
    out: list[WarehouseCreditVariance] = []
    for item in items:
        derived = new_warehouse_credit_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_warehouse_credit_variance(item: WarehouseCreditVariance) -> float:
    return budget_milestone_weight(6, True)


def summarize_idle_cluster_records_for_variance(items: list[IdleClusterRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_warehouse_credit_variances_from_record(items: list[IdleClusterRecord]) -> list[WarehouseCreditVariance]:
    out: list[WarehouseCreditVariance] = []
    for item in items:
        derived = new_warehouse_credit_variance(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_warehouse_credit_variance(item: WarehouseCreditVariance) -> float:
    return idle_cluster_allocation_weight(1, True)
