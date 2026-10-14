"""Legacy profile metrics: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyProfileMetricStatus(StrEnum):
    """Where a legacy profile metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyProfileMetric:
    """A legacy profile metric. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    limit: int
    row_count: int
    quantity: int
    job_id: str
    column: str
    checksum: str
    updated_at: int
    status: LegacyProfileMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileMetricStatus) -> bool:
        match self.status:
            case LegacyProfileMetricStatus.PLANNED:
                match next_:
                    case LegacyProfileMetricStatus.SCHEDULED:
                        return True
                return False
            case LegacyProfileMetricStatus.SCHEDULED:
                match next_:
                    case LegacyProfileMetricStatus.COMPLETED | LegacyProfileMetricStatus.CANCELLED:
                        return True
                return False
            case LegacyProfileMetricStatus.IN_PROGRESS:
                match next_:
                    case LegacyProfileMetricStatus.COMPLETED:
                        return True
                return False
            case LegacyProfileMetricStatus.COMPLETED:
                match next_:
                    case LegacyProfileMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyProfileMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.row_count) + float(self.limit), 2)

    def copy(self) -> LegacyProfileMetric:
        return LegacyProfileMetric(
            code=self.code,
            name=self.name,
            partition=self.partition,
            limit=self.limit,
            row_count=self.row_count,
            quantity=self.quantity,
            job_id=self.job_id,
            column=self.column,
            checksum=self.checksum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_profile_metric(code: str, name: str) -> LegacyProfileMetric:
    """Starts a legacy profile metric in status planned."""
    return LegacyProfileMetric(
        code=code,
        name=name,
        partition="",
        limit=0,
        row_count=0,
        quantity=0,
        job_id="",
        column="",
        checksum="",
        updated_at=0,
        status=LegacyProfileMetricStatus.PLANNED,
    )


class LegacyProfileMetricRule(Protocol):
    """A rule a legacy profile metric must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileMetric) -> list[str]: ...


@dataclass
class LegacyProfileMetricRequiredPartitionRule:
    message: str

    def check(self, item: LegacyProfileMetric) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileMetricRequiredJobIdRule:
    message: str

    def check(self, item: LegacyProfileMetric) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyProfileMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LegacyProfileMetricPartitionLengthRule:
    max_length: int

    def check(self, item: LegacyProfileMetric) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileMetricValidator:
    """Runs every rule of a legacy profile metric."""

    rules: list[LegacyProfileMetricRule]

    def validate(self, item: LegacyProfileMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyProfileMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_metric_validator() -> LegacyProfileMetricValidator:
    return LegacyProfileMetricValidator(
        rules=[LegacyProfileMetricRequiredPartitionRule(message="legacy profile metric needs an entry"), LegacyProfileMetricRequiredJobIdRule(message="legacy profile metric needs a value"), LegacyProfileMetricLimitRangeRule(min=1000, max=86400), LegacyProfileMetricPartitionLengthRule(max_length=3600)],
    )


class LegacyProfileMetricStore(Protocol):
    """Keeps legacy profile metrics by code."""

    def find(self, code: str) -> LegacyProfileMetric | None: ...

    def save(self, item: LegacyProfileMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileMetric]: ...


@dataclass
class MemoryLegacyProfileMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileMetric]
    order: list[str]

    def find(self, code: str) -> LegacyProfileMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileMetric) -> None:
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

    def list(self) -> list[LegacyProfileMetric]:
        out: list[LegacyProfileMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_metric_store() -> LegacyProfileMetricStore:
    return MemoryLegacyProfileMetricStore(items={}, order=[])


@dataclass
class CachedLegacyProfileMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileMetricStore
    entries: dict[str, LegacyProfileMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileMetric]:
        return self.inner.list()


def new_cached_legacy_profile_metric_store(
    inner: MemoryLegacyProfileMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileMetricStore:
    return CachedLegacyProfileMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileMetricQuery:
    """Selects legacy profile metrics. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileMetric) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileMetric]) -> list[LegacyProfileMetric]:
        matched: list[LegacyProfileMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_metrics(
    store: LegacyProfileMetricStore,
    query: LegacyProfileMetricQuery,
) -> list[LegacyProfileMetric]:
    return query.apply(store.list())


class LegacyProfileMetricFactor(Protocol):
    """One step of the legacy profile metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyProfileMetric, value: float) -> float: ...


@dataclass
class NameLegacyProfileMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyProfileMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyProfileMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyProfileMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyProfileMetricQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LegacyProfileMetric, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class LegacyProfileMetricEngine:
    """Runs the legacy profile metric steps in order and keeps a trace of each."""

    steps: list[LegacyProfileMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyProfileMetric) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LegacyProfileMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_profile_metric_engine() -> LegacyProfileMetricEngine:
    return LegacyProfileMetricEngine(
        steps=[NameLegacyProfileMetricAdjuster(factors={"south": 0.78}), TieredLegacyProfileMetricAdjuster(bounds=[1525.0, 2006.0, 6953.0], rates=[0.97, 1.09, 1.11]), LegacyProfileMetricQuantityOffsetAdjuster(weight=0.51)],
        trace=[],
        floor=2.9,
        ceiling=70848.6,
    )


@dataclass
class LegacyProfileMetricView:
    """How screens and exports show a legacy profile metric."""

    code: str
    name_text: str
    partition_text: str
    limit: str
    row_count_text: str
    quantity: str
    job_id: str
    column: str
    checksum: str
    updated_at_text: str
    status_label: str


def to_legacy_profile_metric_view(item: LegacyProfileMetric) -> LegacyProfileMetricView:
    return LegacyProfileMetricView(
        code=truncate(item.code, 40),
        name_text=item.name,
        partition_text=truncate(item.partition, 64),
        limit=str(item.limit),
        row_count_text=str(item.row_count),
        quantity=str(item.quantity),
        job_id=item.job_id,
        column=truncate(item.column, 120),
        checksum=item.checksum,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_profile_metric_views(items: list[LegacyProfileMetric]) -> list[LegacyProfileMetricView]:
    views: list[LegacyProfileMetricView] = []
    for item in items:
        views.append(to_legacy_profile_metric_view(item))
    return views


def sum_legacy_profile_metric_view(view: LegacyProfileMetricView) -> float:
    parsed_limit = int(view.limit)
    parsed_row_count = int(view.row_count_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_limit) + float(parsed_row_count) + float(parsed_quantity)


@dataclass
class LegacyProfileMetricReport:
    """Totals of legacy profile metrics by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_profile_metric_report(
    title: str,
    items: list[LegacyProfileMetric],
    clock: Clock,
) -> LegacyProfileMetricReport:
    groups: dict[str, list[LegacyProfileMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyProfileMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LegacyProfileMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyProfileMetricDesk:
    """Moves legacy profile metrics through their life cycle and keeps a journal of what it did."""

    store: LegacyProfileMetricStore
    validator: LegacyProfileMetricValidator
    clock: Clock
    journal: list[str]
    engine: LegacyProfileMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyProfileMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyProfileMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile metric {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_profile_metric_desk(store: LegacyProfileMetricStore, clock: Clock) -> LegacyProfileMetricDesk:
    return LegacyProfileMetricDesk(
        store=store,
        validator=default_legacy_profile_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_profile_metric_engine(),
    )


def merge_legacy_profile_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_profile_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57720.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57720.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_profile_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
