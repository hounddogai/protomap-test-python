"""Pending certification assignments: the record, its validation rules, stores, calculation, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingCertificationAssignmentStatus(StrEnum):
    """Where a pending certification assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingCertificationAssignment:
    """A pending certification assignment. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    quantity: int
    cost: float
    active: bool
    freshness_hours: int
    timezone: str
    checksum: str
    minimum: float
    status: PendingCertificationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCertificationAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingCertificationAssignmentStatus) -> bool:
        match self.status:
            case PendingCertificationAssignmentStatus.PLANNED:
                match next_:
                    case PendingCertificationAssignmentStatus.SCHEDULED | PendingCertificationAssignmentStatus.IN_PROGRESS:
                        return True
                return False
            case PendingCertificationAssignmentStatus.SCHEDULED:
                match next_:
                    case PendingCertificationAssignmentStatus.IN_PROGRESS | PendingCertificationAssignmentStatus.COMPLETED:
                        return True
                return False
            case PendingCertificationAssignmentStatus.IN_PROGRESS:
                return next_ == PendingCertificationAssignmentStatus.CANCELLED
            case PendingCertificationAssignmentStatus.COMPLETED:
                return next_ == PendingCertificationAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: PendingCertificationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending certification assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(self.minimum * float(self.freshness_hours), 2)

    def copy(self) -> PendingCertificationAssignment:
        return PendingCertificationAssignment(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            quantity=self.quantity,
            cost=self.cost,
            active=self.active,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            checksum=self.checksum,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_certification_assignment(code: str, label: str) -> PendingCertificationAssignment:
    """Starts a pending certification assignment in status planned."""
    return PendingCertificationAssignment(
        code=code,
        label=label,
        accuracy=0.0,
        quantity=0,
        cost=0.0,
        active=False,
        freshness_hours=0,
        timezone="",
        checksum="",
        minimum=0.0,
        status=PendingCertificationAssignmentStatus.PLANNED,
    )


class PendingCertificationAssignmentRule(Protocol):
    """A rule a pending certification assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingCertificationAssignment) -> list[str]: ...


@dataclass
class PendingCertificationAssignmentTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCertificationAssignmentCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCertificationAssignmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCertificationAssignmentAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCertificationAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCertificationAssignmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PendingCertificationAssignment) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PendingCertificationAssignmentValidator:
    """Runs every rule of a pending certification assignment."""

    rules: list[PendingCertificationAssignmentRule]

    def validate(self, item: PendingCertificationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCertificationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCertificationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_certification_assignment_validator() -> PendingCertificationAssignmentValidator:
    return PendingCertificationAssignmentValidator(
        rules=[PendingCertificationAssignmentTimezoneLengthRule(max_length=3600), PendingCertificationAssignmentCostRangeRule(min=3.4, max=3799.6), PendingCertificationAssignmentQuantityRangeRule(min=80, max=120), PendingCertificationAssignmentAccuracyRangeRule(min=7.7, max=411.5), PendingCertificationAssignmentRequiredCodeRule(message="pending certification assignment needs a value"), PendingCertificationAssignmentFreshnessHoursRangeRule(min=1000, max=1000)],
    )


class PendingCertificationAssignmentStore(Protocol):
    """Keeps pending certification assignments by code."""

    def find(self, code: str) -> PendingCertificationAssignment | None: ...

    def save(self, item: PendingCertificationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCertificationAssignment]: ...


@dataclass
class MemoryPendingCertificationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCertificationAssignment]
    order: list[str]

    def find(self, code: str) -> PendingCertificationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCertificationAssignment) -> None:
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

    def list(self) -> list[PendingCertificationAssignment]:
        out: list[PendingCertificationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_certification_assignment_store() -> PendingCertificationAssignmentStore:
    return MemoryPendingCertificationAssignmentStore(items={}, order=[])


@dataclass
class CachedPendingCertificationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCertificationAssignmentStore
    entries: dict[str, PendingCertificationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCertificationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCertificationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCertificationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCertificationAssignment]:
        return self.inner.list()


def new_cached_pending_certification_assignment_store(
    inner: MemoryPendingCertificationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PendingCertificationAssignmentStore:
    return CachedPendingCertificationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCertificationAssignmentQuery:
    """Selects pending certification assignments. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCertificationAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCertificationAssignment]) -> list[PendingCertificationAssignment]:
        matched: list[PendingCertificationAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_certification_assignments(
    store: PendingCertificationAssignmentStore,
    query: PendingCertificationAssignmentQuery,
) -> list[PendingCertificationAssignment]:
    return query.apply(store.list())


class PendingCertificationAssignmentModifier(Protocol):
    """One step of the pending certification assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float: ...


@dataclass
class LabelPendingCertificationAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingCertificationAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingCertificationAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingCertificationAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingCertificationAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPendingCertificationAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCertificationAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCertificationAssignmentEngine:
    """Runs the pending certification assignment steps in order and keeps a trace of each."""

    steps: list[PendingCertificationAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingCertificationAssignment) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingCertificationAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_certification_assignment_engine(flags: Registry) -> PendingCertificationAssignmentEngine:
    return PendingCertificationAssignmentEngine(
        steps=[LabelPendingCertificationAssignmentAdjuster(factors={"central": 0.71, "retail": 1.02}), MinimumPendingCertificationAssignmentAdjuster(minimum=44.8), CapPendingCertificationAssignmentAdjuster(cap=20686.0), PercentPendingCertificationAssignmentAdjuster(percent=3.8), TieredPendingCertificationAssignmentAdjuster(bounds=[2501.0, 2787.0, 4637.0], rates=[1.01, 0.94, 0.9]), FlaggedPendingCertificationAssignmentAdjuster(flags=flags, flag="pending-certification-assignment-rolling", percent=-1.5)],
        trace=[],
        floor=4.9,
        ceiling=56054.1,
    )


@dataclass
class PendingCertificationAssignmentReport:
    """Totals of pending certification assignments by label."""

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


def build_pending_certification_assignment_report(
    title: str,
    items: list[PendingCertificationAssignment],
    clock: Clock,
) -> PendingCertificationAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingCertificationAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_certification_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_certification_assignment_code(code: str) -> str:
    """Puts a pending certification assignment code in its canonical PCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCA-"):
        return clean
    return f"PCA-{clean.replace(' ', '-')}"


def pending_certification_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_certification_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
