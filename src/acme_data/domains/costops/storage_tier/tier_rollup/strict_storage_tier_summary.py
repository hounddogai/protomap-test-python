"""Strict storage tier summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_proposal.primary_idle_cluster_cycle import (
    PrimaryIdleClusterCycle,
    primary_idle_cluster_cycle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictStorageTierSummaryStatus(StrEnum):
    """Where a strict storage tier summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictStorageTierSummary:
    """One strict storage tier summary, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    dataset_id: str
    freshness_hours: int
    owner_id: str
    rate: float
    status: StrictStorageTierSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStorageTierSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictStorageTierSummaryStatus) -> bool:
        match self.status:
            case StrictStorageTierSummaryStatus.IDLE:
                match next_:
                    case StrictStorageTierSummaryStatus.READY | StrictStorageTierSummaryStatus.STOPPED:
                        return True
                return False
            case StrictStorageTierSummaryStatus.WARMING:
                return next_ == StrictStorageTierSummaryStatus.READY or next_ == StrictStorageTierSummaryStatus.STOPPED
            case StrictStorageTierSummaryStatus.READY:
                return next_ == StrictStorageTierSummaryStatus.DRAINING or next_ == StrictStorageTierSummaryStatus.STOPPED
            case StrictStorageTierSummaryStatus.DRAINING:
                match next_:
                    case StrictStorageTierSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStorageTierSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict storage tier summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict storage tier summary'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.freshness_hours) + float(self.priority), 2)

    def copy(self) -> StrictStorageTierSummary:
        return StrictStorageTierSummary(
            code=self.code,
            label=self.label,
            priority=self.priority,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_storage_tier_summary(code: str, label: str) -> StrictStorageTierSummary:
    """Starts a strict storage tier summary in status idle."""
    return StrictStorageTierSummary(
        code=code,
        label=label,
        priority=0,
        dataset_id="",
        freshness_hours=0,
        owner_id="",
        rate=0.0,
        status=StrictStorageTierSummaryStatus.IDLE,
    )


class StrictStorageTierSummaryRule(Protocol):
    """A rule a strict storage tier summary must pass. Check returns its problems, or none."""

    def check(self, item: StrictStorageTierSummary) -> list[str]: ...


@dataclass
class StrictStorageTierSummaryOwnerIdLengthRule:
    max_length: int

    def check(self, item: StrictStorageTierSummary) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStorageTierSummaryCodeLengthRule:
    max_length: int

    def check(self, item: StrictStorageTierSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStorageTierSummaryRequiredLabelRule:
    message: str

    def check(self, item: StrictStorageTierSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStorageTierSummaryValidator:
    """Runs every rule of a strict storage tier summary."""

    rules: list[StrictStorageTierSummaryRule]

    def validate(self, item: StrictStorageTierSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictStorageTierSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStorageTierSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_storage_tier_summary_validator() -> StrictStorageTierSummaryValidator:
    return StrictStorageTierSummaryValidator(
        rules=[StrictStorageTierSummaryOwnerIdLengthRule(max_length=1000), StrictStorageTierSummaryCodeLengthRule(max_length=80), StrictStorageTierSummaryRequiredLabelRule(message="strict storage tier summary needs a value")],
    )


class StrictStorageTierSummaryStore(Protocol):
    """Keeps strict storage tier summaries by code."""

    def find(self, code: str) -> StrictStorageTierSummary | None: ...

    def save(self, item: StrictStorageTierSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStorageTierSummary]: ...


@dataclass
class MemoryStrictStorageTierSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStorageTierSummary]
    order: list[str]

    def find(self, code: str) -> StrictStorageTierSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStorageTierSummary) -> None:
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

    def list(self) -> list[StrictStorageTierSummary]:
        out: list[StrictStorageTierSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_storage_tier_summary_store() -> StrictStorageTierSummaryStore:
    return MemoryStrictStorageTierSummaryStore(items={}, order=[])


@dataclass
class CachedStrictStorageTierSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStorageTierSummaryStore
    entries: dict[str, StrictStorageTierSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStorageTierSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStorageTierSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStorageTierSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStorageTierSummary]:
        return self.inner.list()


def new_cached_strict_storage_tier_summary_store(
    inner: MemoryStrictStorageTierSummaryStore,
    ttl: int,
    clock: Clock,
) -> StrictStorageTierSummaryStore:
    return CachedStrictStorageTierSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStorageTierSummaryQuery:
    """Selects strict storage tier summaries. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStorageTierSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStorageTierSummary]) -> list[StrictStorageTierSummary]:
        matched: list[StrictStorageTierSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_storage_tier_summaries(
    store: StrictStorageTierSummaryStore,
    query: StrictStorageTierSummaryQuery,
) -> list[StrictStorageTierSummary]:
    return query.apply(store.list())


class StrictStorageTierSummaryStep(Protocol):
    """One step of the strict storage tier summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float: ...


@dataclass
class StrictStorageTierSummaryFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentStrictStorageTierSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictStorageTierSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictStorageTierSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictStorageTierSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStorageTierSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictStorageTierSummaryEngine:
    """Runs the strict storage tier summary steps in order and keeps a trace of each."""

    steps: list[StrictStorageTierSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictStorageTierSummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStorageTierSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_storage_tier_summary_engine() -> StrictStorageTierSummaryEngine:
    return StrictStorageTierSummaryEngine(
        steps=[StrictStorageTierSummaryFreshnessHoursOffsetAdjuster(weight=1.37), PercentStrictStorageTierSummaryAdjuster(percent=-5.2), CapStrictStorageTierSummaryAdjuster(cap=2645.0), RoundingStrictStorageTierSummaryAdjuster(step=0.05), TieredStrictStorageTierSummaryAdjuster(bounds=[4655.0, 7600.0, 9595.0, 9945.0], rates=[0.95, 0.98, 1.02, 0.87])],
        trace=[],
        floor=0.9,
        ceiling=4607.9,
    )


@dataclass
class StrictStorageTierSummaryView:
    """How screens and exports show a strict storage tier summary."""

    code: str
    label: str
    priority: str
    dataset_id_text: str
    freshness_hours: str
    owner_id_text: str
    rate: str
    status_label: str


def to_strict_storage_tier_summary_view(item: StrictStorageTierSummary) -> StrictStorageTierSummaryView:
    return StrictStorageTierSummaryView(
        code=truncate(item.code, 40),
        label=item.label,
        priority=str(item.priority),
        dataset_id_text=item.dataset_id,
        freshness_hours=str(item.freshness_hours),
        owner_id_text=item.owner_id,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_storage_tier_summary_views(
    items: list[StrictStorageTierSummary],
) -> list[StrictStorageTierSummaryView]:
    views: list[StrictStorageTierSummaryView] = []
    for item in items:
        views.append(to_strict_storage_tier_summary_view(item))
    return views


def sum_strict_storage_tier_summary_view(view: StrictStorageTierSummaryView) -> float:
    parsed_priority = int(view.priority)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_rate = float(view.rate)
    return float(parsed_priority) + float(parsed_freshness_hours) + parsed_rate


@dataclass
class StrictStorageTierSummaryReport:
    """Totals of strict storage tier summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_storage_tier_summary_report(
    title: str,
    items: list[StrictStorageTierSummary],
    clock: Clock,
) -> StrictStorageTierSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return StrictStorageTierSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictStorageTierSummaryWorkflow:
    """Moves strict storage tier summaries through their life cycle and keeps a journal of what it did."""

    store: StrictStorageTierSummaryStore
    validator: StrictStorageTierSummaryValidator
    clock: Clock
    journal: list[str]
    engine: StrictStorageTierSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict storage tier summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictStorageTierSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict storage tier summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictStorageTierSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict storage tier summary {code} not found")
        result = self.engine.price(item)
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


def new_strict_storage_tier_summary_workflow(
    store: StrictStorageTierSummaryStore,
    clock: Clock,
) -> StrictStorageTierSummaryWorkflow:
    return StrictStorageTierSummaryWorkflow(
        store=store,
        validator=default_strict_storage_tier_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_storage_tier_summary_engine(),
    )


def strict_storage_tier_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11375.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11375.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_storage_tier_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_storage_tier_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_primary_idle_cluster_cycles_for_summary(items: list[PrimaryIdleClusterCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_storage_tier_summaries_from_cycle(
    items: list[PrimaryIdleClusterCycle],
) -> list[StrictStorageTierSummary]:
    out: list[StrictStorageTierSummary] = []
    for item in items:
        derived = new_strict_storage_tier_summary(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_strict_storage_tier_summary(item: StrictStorageTierSummary) -> str:
    return primary_idle_cluster_cycle_bucket(item.adjusted_load())
