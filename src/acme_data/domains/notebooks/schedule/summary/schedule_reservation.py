"""Schedule reservations: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.digest.capped_cell_run_estimate import CappedCellRunEstimate
from acme_data.domains.notebooks.cell_run.digest.tiered_cell_run_quota import tiered_cell_run_quota_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleReservationStatus(StrEnum):
    """Where a schedule reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleReservation:
    """The record of a schedule reservation and its current status."""

    code: str
    label: str
    capacity: int
    weight: float
    region: str
    updated_at: int
    attempts: int
    active: bool
    dataset_id: str
    status: ScheduleReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleReservationStatus) -> bool:
        match self.status:
            case ScheduleReservationStatus.DRAFT:
                match next_:
                    case ScheduleReservationStatus.CLOSED:
                        return True
                return False
            case ScheduleReservationStatus.PENDING:
                match next_:
                    case ScheduleReservationStatus.ACTIVE | ScheduleReservationStatus.CLOSED:
                        return True
                return False
            case ScheduleReservationStatus.ACTIVE:
                return next_ == ScheduleReservationStatus.CLOSED
            case ScheduleReservationStatus.SUSPENDED:
                match next_:
                    case ScheduleReservationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'schedule reservation'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.attempts) - self.weight, 2)

    def copy(self) -> ScheduleReservation:
        return ScheduleReservation(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            weight=self.weight,
            region=self.region,
            updated_at=self.updated_at,
            attempts=self.attempts,
            active=self.active,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schedule_reservation(code: str, label: str) -> ScheduleReservation:
    """Starts a schedule reservation in status draft."""
    return ScheduleReservation(
        code=code,
        label=label,
        capacity=0,
        weight=0.0,
        region="",
        updated_at=0,
        attempts=0,
        active=False,
        dataset_id="",
        status=ScheduleReservationStatus.DRAFT,
    )


class ScheduleReservationRule(Protocol):
    """A rule a schedule reservation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleReservation) -> list[str]: ...


@dataclass
class ScheduleReservationAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduleReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ScheduleReservationActiveGuardRule:
    limit: int

    def check(self, item: ScheduleReservation) -> list[str]:
        if item.active and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while active"]
        return []


@dataclass
class ScheduleReservationLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleReservationValidator:
    """Runs every rule of a schedule reservation."""

    rules: list[ScheduleReservationRule]

    def validate(self, item: ScheduleReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_reservation_validator() -> ScheduleReservationValidator:
    return ScheduleReservationValidator(
        rules=[ScheduleReservationAllowedLabelRule(allowed=["pending", "tiered", "scheduled"]), ScheduleReservationActiveGuardRule(limit=255), ScheduleReservationLabelLengthRule(max_length=86400)],
    )


class ScheduleReservationStore(Protocol):
    """Keeps schedule reservations by code."""

    def find(self, code: str) -> ScheduleReservation | None: ...

    def save(self, item: ScheduleReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleReservation]: ...


@dataclass
class MemoryScheduleReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleReservation]
    order: list[str]

    def find(self, code: str) -> ScheduleReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleReservation) -> None:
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

    def list(self) -> list[ScheduleReservation]:
        out: list[ScheduleReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_reservation_store() -> ScheduleReservationStore:
    return MemoryScheduleReservationStore(items={}, order=[])


@dataclass
class CachedScheduleReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleReservationStore
    entries: dict[str, ScheduleReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleReservation]:
        return self.inner.list()


def new_cached_schedule_reservation_store(
    inner: MemoryScheduleReservationStore,
    ttl: int,
    clock: Clock,
) -> ScheduleReservationStore:
    return CachedScheduleReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduleReservationQuery:
    """Selects schedule reservations. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleReservation) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleReservation]) -> list[ScheduleReservation]:
        matched: list[ScheduleReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_reservations(
    store: ScheduleReservationStore,
    query: ScheduleReservationQuery,
) -> list[ScheduleReservation]:
    return query.apply(store.list())


class ScheduleReservationStep(Protocol):
    """One step of the schedule reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleReservation, value: float) -> float: ...


@dataclass
class MinimumScheduleReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionScheduleReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ScheduleReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduleReservationCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ScheduleReservation, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CapScheduleReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleReservationEngine:
    """Runs the schedule reservation steps in order and keeps a trace of each."""

    steps: list[ScheduleReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduleReservation) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ScheduleReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_reservation_engine() -> ScheduleReservationEngine:
    return ScheduleReservationEngine(
        steps=[MinimumScheduleReservationAdjuster(minimum=43.1), RegionScheduleReservationAdjuster(factors={"east": 0.85, "central": 1.03}), ScheduleReservationCapacityOffsetAdjuster(weight=1.33), CapScheduleReservationAdjuster(cap=11099.0)],
        trace=[],
        floor=3.7,
        ceiling=47954.5,
    )


@dataclass
class ScheduleReservationReport:
    """Totals of schedule reservations by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_schedule_reservation_report(
    title: str,
    items: list[ScheduleReservation],
    clock: Clock,
) -> ScheduleReservationReport:
    groups: dict[str, list[ScheduleReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ScheduleReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleReservationService:
    """Moves schedule reservations through their life cycle and keeps a journal of what it did."""

    store: ScheduleReservationStore
    validator: ScheduleReservationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_schedule_reservation_service(store: ScheduleReservationStore, clock: Clock) -> ScheduleReservationService:
    return ScheduleReservationService(
        store=store,
        validator=default_schedule_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_reservation_engine(),
    )


def schedule_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def schedule_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61865.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61865.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_capped_cell_run_estimates_for_reservation(items: list[CappedCellRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_schedule_reservations_from_estimate(items: list[CappedCellRunEstimate]) -> list[ScheduleReservation]:
    out: list[ScheduleReservation] = []
    for item in items:
        derived = new_schedule_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_schedule_reservation(item: ScheduleReservation) -> float:
    return tiered_cell_run_quota_weight(3, True)
