"""Pending schedule reservations: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.item.snapshot_checkpoint import SnapshotCheckpoint
from acme_data.domains.notebooks.snapshot.item.snapshot_item import classify_snapshot_item
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingScheduleReservationStatus(StrEnum):
    """Where a pending schedule reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingScheduleReservation:
    """One pending schedule reservation, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    created_at: int
    approved: bool
    status: PendingScheduleReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingScheduleReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingScheduleReservationStatus) -> bool:
        match self.status:
            case PendingScheduleReservationStatus.PLANNED:
                match next_:
                    case PendingScheduleReservationStatus.IN_PROGRESS | PendingScheduleReservationStatus.CANCELLED:
                        return True
                return False
            case PendingScheduleReservationStatus.SCHEDULED:
                return next_ == PendingScheduleReservationStatus.COMPLETED
            case PendingScheduleReservationStatus.IN_PROGRESS:
                match next_:
                    case PendingScheduleReservationStatus.CANCELLED:
                        return True
                return False
            case PendingScheduleReservationStatus.COMPLETED:
                return next_ == PendingScheduleReservationStatus.CANCELLED
        return False

    def move_to(self, next_: PendingScheduleReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending schedule reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> PendingScheduleReservation:
        return PendingScheduleReservation(
            code=self.code,
            title=self.title,
            tags=self.tags,
            created_at=self.created_at,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_schedule_reservation(code: str, title: str) -> PendingScheduleReservation:
    """Starts a pending schedule reservation in status planned."""
    return PendingScheduleReservation(
        code=code,
        title=title,
        tags=[],
        created_at=0,
        approved=False,
        status=PendingScheduleReservationStatus.PLANNED,
    )


class PendingScheduleReservationRule(Protocol):
    """A rule a pending schedule reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingScheduleReservation) -> list[str]: ...


@dataclass
class PendingScheduleReservationApprovedGuardRule:
    limit: int

    def check(self, item: PendingScheduleReservation) -> list[str]:
        if item.approved and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingScheduleReservationRequiredCodeRule:
    message: str

    def check(self, item: PendingScheduleReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingScheduleReservationTitleLengthRule:
    max_length: int

    def check(self, item: PendingScheduleReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingScheduleReservationRequiredTitleRule:
    message: str

    def check(self, item: PendingScheduleReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingScheduleReservationValidator:
    """Runs every rule of a pending schedule reservation."""

    rules: list[PendingScheduleReservationRule]

    def validate(self, item: PendingScheduleReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingScheduleReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingScheduleReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_schedule_reservation_validator() -> PendingScheduleReservationValidator:
    return PendingScheduleReservationValidator(
        rules=[PendingScheduleReservationApprovedGuardRule(limit=255), PendingScheduleReservationRequiredCodeRule(message="pending schedule reservation needs an entry"), PendingScheduleReservationTitleLengthRule(max_length=16), PendingScheduleReservationRequiredTitleRule(message="pending schedule reservation needs this field")],
    )


class PendingScheduleReservationStore(Protocol):
    """Keeps pending schedule reservations by code."""

    def find(self, code: str) -> PendingScheduleReservation | None: ...

    def save(self, item: PendingScheduleReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingScheduleReservation]: ...


@dataclass
class MemoryPendingScheduleReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingScheduleReservation]
    order: list[str]

    def find(self, code: str) -> PendingScheduleReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingScheduleReservation) -> None:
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

    def list(self) -> list[PendingScheduleReservation]:
        out: list[PendingScheduleReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_schedule_reservation_store() -> PendingScheduleReservationStore:
    return MemoryPendingScheduleReservationStore(items={}, order=[])


@dataclass
class CachedPendingScheduleReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingScheduleReservationStore
    entries: dict[str, PendingScheduleReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingScheduleReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingScheduleReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingScheduleReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingScheduleReservation]:
        return self.inner.list()


def new_cached_pending_schedule_reservation_store(
    inner: MemoryPendingScheduleReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingScheduleReservationStore:
    return CachedPendingScheduleReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingScheduleReservationQuery:
    """Selects pending schedule reservations. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingScheduleReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingScheduleReservation]) -> list[PendingScheduleReservation]:
        matched: list[PendingScheduleReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_schedule_reservations(
    store: PendingScheduleReservationStore,
    query: PendingScheduleReservationQuery,
) -> list[PendingScheduleReservation]:
    return query.apply(store.list())


class PendingScheduleReservationAdjuster(Protocol):
    """One step of the pending schedule reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingScheduleReservation, value: float) -> float: ...


@dataclass
class MinimumPendingScheduleReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingScheduleReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingScheduleReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingScheduleReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingScheduleReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingScheduleReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPendingScheduleReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingScheduleReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingScheduleReservationCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PendingScheduleReservation, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PendingScheduleReservationEngine:
    """Runs the pending schedule reservation steps in order and keeps a trace of each."""

    steps: list[PendingScheduleReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingScheduleReservation) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingScheduleReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_schedule_reservation_engine(flags: Registry) -> PendingScheduleReservationEngine:
    return PendingScheduleReservationEngine(
        steps=[MinimumPendingScheduleReservationAdjuster(minimum=5.3), TieredPendingScheduleReservationAdjuster(bounds=[266.0, 5159.0, 8126.0], rates=[0.97, 1.09, 0.89]), RoundingPendingScheduleReservationAdjuster(step=0.5), FlaggedPendingScheduleReservationAdjuster(flags=flags, flag="pending-schedule-reservation-lenient", percent=4.4), PendingScheduleReservationCreatedAtOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=3.6,
        ceiling=73846.8,
    )


@dataclass
class PendingScheduleReservationView:
    """How screens and exports show a pending schedule reservation."""

    code: str
    title_text: str
    created_at_text: str
    approved_text: str
    status_label: str


def to_pending_schedule_reservation_view(item: PendingScheduleReservation) -> PendingScheduleReservationView:
    return PendingScheduleReservationView(
        code=truncate(item.code, 64),
        title_text=item.title,
        created_at_text=str(item.created_at),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_pending_schedule_reservation_views(
    items: list[PendingScheduleReservation],
) -> list[PendingScheduleReservationView]:
    views: list[PendingScheduleReservationView] = []
    for item in items:
        views.append(to_pending_schedule_reservation_view(item))
    return views


def sum_pending_schedule_reservation_view(view: PendingScheduleReservationView) -> float:
    parsed_created_at = int(view.created_at_text)
    return float(parsed_created_at)


@dataclass
class PendingScheduleReservationReport:
    """Totals of pending schedule reservations by title."""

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


def build_pending_schedule_reservation_report(
    title: str,
    items: list[PendingScheduleReservation],
    clock: Clock,
) -> PendingScheduleReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingScheduleReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_schedule_reservation(score: float) -> str:
    """Names the band a pending schedule reservation score falls in."""
    if score < 2.5:
        return "ok"
    if score < 61.1:
        return "elevated"
    if score < 98.8:
        return "medium"
    return "watch"


def normalize_pending_schedule_reservation_code(code: str) -> str:
    """Puts a pending schedule reservation code in its canonical PSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSR-"):
        return clean
    return f"PSR-{clean.replace(' ', '-')}"


def pending_schedule_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_schedule_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-schedule-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_snapshot_checkpoints_for_reservation(items: list[SnapshotCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_pending_schedule_reservations_from_checkpoint(
    items: list[SnapshotCheckpoint],
) -> list[PendingScheduleReservation]:
    out: list[PendingScheduleReservation] = []
    for item in items:
        derived = new_pending_schedule_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_pending_schedule_reservation(item: PendingScheduleReservation) -> str:
    return classify_snapshot_item(item.measured_value())
