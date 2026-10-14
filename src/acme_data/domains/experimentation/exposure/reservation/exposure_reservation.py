"""Exposure reservations: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureReservationStatus(StrEnum):
    """Where a exposure reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExposureReservation:
    """A exposure reservation as the exposure team keeps it."""

    code: str
    title: str
    unit: str
    minimum: float
    floor_value: float
    amount: float
    priority: int
    tags: list[str]
    region: str
    attempts: int
    cost: float
    status: ExposureReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExposureReservationStatus) -> bool:
        match self.status:
            case ExposureReservationStatus.PLANNED:
                match next_:
                    case ExposureReservationStatus.IN_PROGRESS | ExposureReservationStatus.CANCELLED:
                        return True
                return False
            case ExposureReservationStatus.SCHEDULED:
                match next_:
                    case ExposureReservationStatus.CANCELLED:
                        return True
                return False
            case ExposureReservationStatus.IN_PROGRESS:
                match next_:
                    case ExposureReservationStatus.CANCELLED:
                        return True
                return False
            case ExposureReservationStatus.COMPLETED:
                return next_ == ExposureReservationStatus.CANCELLED
        return False

    def move_to(self, next_: ExposureReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.minimum - float(self.priority), 2)

    def copy(self) -> ExposureReservation:
        return ExposureReservation(
            code=self.code,
            title=self.title,
            unit=self.unit,
            minimum=self.minimum,
            floor_value=self.floor_value,
            amount=self.amount,
            priority=self.priority,
            tags=self.tags,
            region=self.region,
            attempts=self.attempts,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_exposure_reservation(code: str, title: str) -> ExposureReservation:
    """Starts a exposure reservation in status planned."""
    return ExposureReservation(
        code=code,
        title=title,
        unit="",
        minimum=0.0,
        floor_value=0.0,
        amount=0.0,
        priority=0,
        tags=[],
        region="",
        attempts=0,
        cost=0.0,
        status=ExposureReservationStatus.PLANNED,
    )


class ExposureReservationRule(Protocol):
    """A rule a exposure reservation must pass. Check returns its problems, or none."""

    def check(self, item: ExposureReservation) -> list[str]: ...


@dataclass
class ExposureReservationAmountRangeRule:
    min: float
    max: float

    def check(self, item: ExposureReservation) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureReservationRequiredUnitRule:
    message: str

    def check(self, item: ExposureReservation) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureReservationRequiredTitleRule:
    message: str

    def check(self, item: ExposureReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureReservationPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ExposureReservation) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ExposureReservationRegionLengthRule:
    max_length: int

    def check(self, item: ExposureReservation) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureReservationValidator:
    """Runs every rule of a exposure reservation."""

    rules: list[ExposureReservationRule]

    def validate(self, item: ExposureReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_reservation_validator() -> ExposureReservationValidator:
    return ExposureReservationValidator(
        rules=[ExposureReservationAmountRangeRule(min=3.2, max=1527.1), ExposureReservationRequiredUnitRule(message="exposure reservation needs a value"), ExposureReservationRequiredTitleRule(message="exposure reservation needs this field"), ExposureReservationPriorityRangeRule(min=255, max=1000), ExposureReservationRegionLengthRule(max_length=16)],
    )


class ExposureReservationStore(Protocol):
    """Keeps exposure reservations by code."""

    def find(self, code: str) -> ExposureReservation | None: ...

    def save(self, item: ExposureReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureReservation]: ...


@dataclass
class MemoryExposureReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureReservation]
    order: list[str]

    def find(self, code: str) -> ExposureReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureReservation) -> None:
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

    def list(self) -> list[ExposureReservation]:
        out: list[ExposureReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_reservation_store() -> ExposureReservationStore:
    return MemoryExposureReservationStore(items={}, order=[])


@dataclass
class CachedExposureReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureReservationStore
    entries: dict[str, ExposureReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureReservation]:
        return self.inner.list()


def new_cached_exposure_reservation_store(
    inner: MemoryExposureReservationStore,
    ttl: int,
    clock: Clock,
) -> ExposureReservationStore:
    return CachedExposureReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExposureReservationQuery:
    """Selects exposure reservations. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureReservation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureReservation]) -> list[ExposureReservation]:
        matched: list[ExposureReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_reservations(
    store: ExposureReservationStore,
    query: ExposureReservationQuery,
) -> list[ExposureReservation]:
    return query.apply(store.list())


@dataclass
class ExposureReservationReport:
    """Totals of exposure reservations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_exposure_reservation_report(
    title: str,
    items: list[ExposureReservation],
    clock: Clock,
) -> ExposureReservationReport:
    groups: dict[str, list[ExposureReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ExposureReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def exposure_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def exposure_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_exposure_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
