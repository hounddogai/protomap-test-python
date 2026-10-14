"""Adaptive parameter milestones: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_estimate.capped_export_estimate import (
    capped_export_estimate_weight,
)
from acme_data.domains.notebooks.export_item.export_estimate.scheduled_export_override import (
    ScheduledExportOverride,
)
from acme_data.domains.notebooks.schedule.schedule_threshold.seasonal_schedule_snapshot import (
    seasonal_schedule_snapshot_bucket,
)
from acme_data.domains.notebooks.schedule.schedule_threshold.strict_schedule_allocation import (
    StrictScheduleAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveParameterMilestoneStatus(StrEnum):
    """Where a adaptive parameter milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveParameterMilestone:
    """One adaptive parameter milestone, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    ceiling: float
    segment: str
    unit: str
    discount: float
    status: AdaptiveParameterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveParameterMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveParameterMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveParameterMilestoneStatus.NEW:
                return next_ == AdaptiveParameterMilestoneStatus.QUEUED or next_ == AdaptiveParameterMilestoneStatus.DONE
            case AdaptiveParameterMilestoneStatus.QUEUED:
                match next_:
                    case AdaptiveParameterMilestoneStatus.RUNNING | AdaptiveParameterMilestoneStatus.DONE:
                        return True
                return False
            case AdaptiveParameterMilestoneStatus.RUNNING:
                match next_:
                    case AdaptiveParameterMilestoneStatus.DONE | AdaptiveParameterMilestoneStatus.FAILED:
                        return True
                return False
            case AdaptiveParameterMilestoneStatus.DONE:
                return next_ == AdaptiveParameterMilestoneStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveParameterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive parameter milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'adaptive parameter milestone'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ceiling * self.discount, 2)

    def copy(self) -> AdaptiveParameterMilestone:
        return AdaptiveParameterMilestone(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            segment=self.segment,
            unit=self.unit,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_parameter_milestone(code: str, label: str) -> AdaptiveParameterMilestone:
    """Starts a adaptive parameter milestone in status new."""
    return AdaptiveParameterMilestone(
        code=code,
        label=label,
        schema_version=0,
        ceiling=0.0,
        segment="",
        unit="",
        discount=0.0,
        status=AdaptiveParameterMilestoneStatus.NEW,
    )


class AdaptiveParameterMilestoneRule(Protocol):
    """A rule a adaptive parameter milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveParameterMilestone) -> list[str]: ...


@dataclass
class AdaptiveParameterMilestoneSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveParameterMilestoneRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveParameterMilestoneAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class AdaptiveParameterMilestoneUnitLengthRule:
    max_length: int

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveParameterMilestoneSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveParameterMilestoneRequiredUnitRule:
    message: str

    def check(self, item: AdaptiveParameterMilestone) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveParameterMilestoneValidator:
    """Runs every rule of a adaptive parameter milestone."""

    rules: list[AdaptiveParameterMilestoneRule]

    def validate(self, item: AdaptiveParameterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveParameterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveParameterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_parameter_milestone_validator() -> AdaptiveParameterMilestoneValidator:
    return AdaptiveParameterMilestoneValidator(
        rules=[AdaptiveParameterMilestoneSegmentLengthRule(max_length=3600), AdaptiveParameterMilestoneRequiredLabelRule(message="adaptive parameter milestone needs an entry"), AdaptiveParameterMilestoneAllowedSegmentRule(allowed=["strict", "weighted", "legacy"]), AdaptiveParameterMilestoneUnitLengthRule(max_length=86400), AdaptiveParameterMilestoneSchemaVersionRangeRule(min=32, max=64), AdaptiveParameterMilestoneRequiredUnitRule(message="adaptive parameter milestone needs an entry")],
    )


class AdaptiveParameterMilestoneStore(Protocol):
    """Keeps adaptive parameter milestones by code."""

    def find(self, code: str) -> AdaptiveParameterMilestone | None: ...

    def save(self, item: AdaptiveParameterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveParameterMilestone]: ...


@dataclass
class MemoryAdaptiveParameterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveParameterMilestone]
    order: list[str]

    def find(self, code: str) -> AdaptiveParameterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveParameterMilestone) -> None:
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

    def list(self) -> list[AdaptiveParameterMilestone]:
        out: list[AdaptiveParameterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_parameter_milestone_store() -> AdaptiveParameterMilestoneStore:
    return MemoryAdaptiveParameterMilestoneStore(items={}, order=[])


@dataclass
class CachedAdaptiveParameterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveParameterMilestoneStore
    entries: dict[str, AdaptiveParameterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveParameterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveParameterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveParameterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveParameterMilestone]:
        return self.inner.list()


def new_cached_adaptive_parameter_milestone_store(
    inner: MemoryAdaptiveParameterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveParameterMilestoneStore:
    return CachedAdaptiveParameterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveParameterMilestoneQuery:
    """Selects adaptive parameter milestones. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveParameterMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveParameterMilestone]) -> list[AdaptiveParameterMilestone]:
        matched: list[AdaptiveParameterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_parameter_milestones(
    store: AdaptiveParameterMilestoneStore,
    query: AdaptiveParameterMilestoneQuery,
) -> list[AdaptiveParameterMilestone]:
    return query.apply(store.list())


class AdaptiveParameterMilestoneStep(Protocol):
    """One step of the adaptive parameter milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveParameterMilestone, value: float) -> float: ...


@dataclass
class SegmentAdaptiveParameterMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveParameterMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveParameterMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveParameterMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveParameterMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveParameterMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAdaptiveParameterMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveParameterMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveParameterMilestoneEngine:
    """Runs the adaptive parameter milestone steps in order and keeps a trace of each."""

    steps: list[AdaptiveParameterMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveParameterMilestone) -> float:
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

    def evaluate_all(self, items: list[AdaptiveParameterMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_parameter_milestone_engine() -> AdaptiveParameterMilestoneEngine:
    return AdaptiveParameterMilestoneEngine(
        steps=[SegmentAdaptiveParameterMilestoneAdjuster(factors={"central": 0.78}), CapAdaptiveParameterMilestoneAdjuster(cap=15087.0), MinimumAdaptiveParameterMilestoneAdjuster(minimum=3.1), TieredAdaptiveParameterMilestoneAdjuster(bounds=[66.0, 3768.0, 7992.0], rates=[1.09, 1.15, 1.2])],
        trace=[],
        floor=3.6,
        ceiling=42954.3,
    )


@dataclass
class AdaptiveParameterMilestoneReport:
    """Totals of adaptive parameter milestones by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_adaptive_parameter_milestone_report(
    title: str,
    items: list[AdaptiveParameterMilestone],
    clock: Clock,
) -> AdaptiveParameterMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveParameterMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveParameterMilestoneDesk:
    """Moves adaptive parameter milestones through their life cycle and keeps a journal of what it did."""

    store: AdaptiveParameterMilestoneStore
    validator: AdaptiveParameterMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveParameterMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive parameter milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveParameterMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive parameter milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveParameterMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive parameter milestone {code} not found")
        result = self.engine.compute(item)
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


def new_adaptive_parameter_milestone_desk(
    store: AdaptiveParameterMilestoneStore,
    clock: Clock,
) -> AdaptiveParameterMilestoneDesk:
    return AdaptiveParameterMilestoneDesk(
        store=store,
        validator=default_adaptive_parameter_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_parameter_milestone_engine(),
    )


def adaptive_parameter_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_parameter_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def adaptive_parameter_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_strict_schedule_allocations_for_milestone(items: list[StrictScheduleAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_adaptive_parameter_milestones_from_allocation(
    items: list[StrictScheduleAllocation],
) -> list[AdaptiveParameterMilestone]:
    out: list[AdaptiveParameterMilestone] = []
    for item in items:
        derived = new_adaptive_parameter_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_adaptive_parameter_milestone(item: AdaptiveParameterMilestone) -> str:
    return seasonal_schedule_snapshot_bucket(item.effective_volume())


def summarize_scheduled_export_overrides_for_milestone(items: list[ScheduledExportOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_adaptive_parameter_milestones_from_override(
    items: list[ScheduledExportOverride],
) -> list[AdaptiveParameterMilestone]:
    out: list[AdaptiveParameterMilestone] = []
    for item in items:
        derived = new_adaptive_parameter_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_adaptive_parameter_milestone(item: AdaptiveParameterMilestone) -> float:
    return capped_export_estimate_weight(3, True)
