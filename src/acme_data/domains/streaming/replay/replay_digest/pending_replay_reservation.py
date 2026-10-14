"""Pending replay reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingReplayReservationStatus(StrEnum):
    """Where a pending replay reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingReplayReservation:
    """One pending replay reservation, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    tags: list[str]
    score: float
    partition: str
    summary: str
    schema_version: int
    pinned: bool
    starts_at: int
    status: PendingReplayReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayReservationStatus) -> bool:
        match self.status:
            case PendingReplayReservationStatus.CREATED:
                match next_:
                    case PendingReplayReservationStatus.VALIDATED | PendingReplayReservationStatus.RETIRED:
                        return True
                return False
            case PendingReplayReservationStatus.VALIDATED:
                match next_:
                    case PendingReplayReservationStatus.RETIRED:
                        return True
                return False
            case PendingReplayReservationStatus.PUBLISHED:
                match next_:
                    case PendingReplayReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingReplayReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.score - float(self.quantity), 2)

    def copy(self) -> PendingReplayReservation:
        return PendingReplayReservation(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            tags=self.tags,
            score=self.score,
            partition=self.partition,
            summary=self.summary,
            schema_version=self.schema_version,
            pinned=self.pinned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_replay_reservation(code: str, title: str) -> PendingReplayReservation:
    """Starts a pending replay reservation in status created."""
    return PendingReplayReservation(
        code=code,
        title=title,
        quantity=0,
        tags=[],
        score=0.0,
        partition="",
        summary="",
        schema_version=0,
        pinned=False,
        starts_at=0,
        status=PendingReplayReservationStatus.CREATED,
    )


class PendingReplayReservationRule(Protocol):
    """A rule a pending replay reservation must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayReservation) -> list[str]: ...


@dataclass
class PendingReplayReservationRequiredPartitionRule:
    message: str

    def check(self, item: PendingReplayReservation) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayReservationRequiredCodeRule:
    message: str

    def check(self, item: PendingReplayReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayReservationRequiredTitleRule:
    message: str

    def check(self, item: PendingReplayReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayReservationRequiredSummaryRule:
    message: str

    def check(self, item: PendingReplayReservation) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayReservationPinnedGuardRule:
    limit: int

    def check(self, item: PendingReplayReservation) -> list[str]:
        if item.pinned and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingReplayReservationSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PendingReplayReservation) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingReplayReservationValidator:
    """Runs every rule of a pending replay reservation."""

    rules: list[PendingReplayReservationRule]

    def validate(self, item: PendingReplayReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingReplayReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_reservation_validator() -> PendingReplayReservationValidator:
    return PendingReplayReservationValidator(
        rules=[PendingReplayReservationRequiredPartitionRule(message="pending replay reservation needs an entry"), PendingReplayReservationRequiredCodeRule(message="pending replay reservation needs a value"), PendingReplayReservationRequiredTitleRule(message="pending replay reservation needs this field"), PendingReplayReservationRequiredSummaryRule(message="pending replay reservation needs an entry"), PendingReplayReservationPinnedGuardRule(limit=32), PendingReplayReservationSchemaVersionRangeRule(min=16, max=16)],
    )


class PendingReplayReservationStore(Protocol):
    """Keeps pending replay reservations by code."""

    def find(self, code: str) -> PendingReplayReservation | None: ...

    def save(self, item: PendingReplayReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayReservation]: ...


@dataclass
class MemoryPendingReplayReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayReservation]
    order: list[str]

    def find(self, code: str) -> PendingReplayReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayReservation) -> None:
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

    def list(self) -> list[PendingReplayReservation]:
        out: list[PendingReplayReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_reservation_store() -> PendingReplayReservationStore:
    return MemoryPendingReplayReservationStore(items={}, order=[])


@dataclass
class CachedPendingReplayReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayReservationStore
    entries: dict[str, PendingReplayReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayReservation]:
        return self.inner.list()


def new_cached_pending_replay_reservation_store(
    inner: MemoryPendingReplayReservationStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayReservationStore:
    return CachedPendingReplayReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingReplayReservationQuery:
    """Selects pending replay reservations. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayReservation]) -> list[PendingReplayReservation]:
        matched: list[PendingReplayReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_reservations(
    store: PendingReplayReservationStore,
    query: PendingReplayReservationQuery,
) -> list[PendingReplayReservation]:
    return query.apply(store.list())


class PendingReplayReservationStep(Protocol):
    """One step of the pending replay reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingReplayReservation, value: float) -> float: ...


@dataclass
class TitlePendingReplayReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingReplayReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingReplayReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingReplayReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingReplayReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingReplayReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingReplayReservationEngine:
    """Runs the pending replay reservation steps in order and keeps a trace of each."""

    steps: list[PendingReplayReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingReplayReservation) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingReplayReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_replay_reservation_engine(flags: Registry) -> PendingReplayReservationEngine:
    return PendingReplayReservationEngine(
        steps=[TitlePendingReplayReservationAdjuster(factors={"north": 0.79, "central": 0.86}), FlaggedPendingReplayReservationAdjuster(flags=flags, flag="pending-replay-reservation-capped", percent=-5.7), MinimumPendingReplayReservationAdjuster(minimum=32.1)],
        trace=[],
        floor=0.1,
        ceiling=72313.6,
    )


@dataclass
class PendingReplayReservationView:
    """How screens and exports show a pending replay reservation."""

    code: str
    title: str
    quantity: str
    score_text: str
    partition_text: str
    summary: str
    schema_version: str
    pinned: str
    starts_at: str
    status_label: str


def to_pending_replay_reservation_view(item: PendingReplayReservation) -> PendingReplayReservationView:
    return PendingReplayReservationView(
        code=truncate(item.code, 120),
        title=item.title,
        quantity=str(item.quantity),
        score_text=format(item.score, ".2f"),
        partition_text=truncate(item.partition, 40),
        summary=item.summary,
        schema_version=str(item.schema_version),
        pinned=f"{item.pinned}",
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_replay_reservation_views(
    items: list[PendingReplayReservation],
) -> list[PendingReplayReservationView]:
    views: list[PendingReplayReservationView] = []
    for item in items:
        views.append(to_pending_replay_reservation_view(item))
    return views


def sum_pending_replay_reservation_view(view: PendingReplayReservationView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_score = float(view.score_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_quantity) + parsed_score + float(parsed_schema_version)


@dataclass
class PendingReplayReservationReport:
    """Totals of pending replay reservations by title."""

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


def build_pending_replay_reservation_report(
    title: str,
    items: list[PendingReplayReservation],
    clock: Clock,
) -> PendingReplayReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingReplayReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingReplayReservationService:
    """Moves pending replay reservations through their life cycle and keeps a journal of what it did."""

    store: PendingReplayReservationStore
    validator: PendingReplayReservationValidator
    clock: Clock
    journal: list[str]
    engine: PendingReplayReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingReplayReservationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingReplayReservationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_replay_reservation_service(
    store: PendingReplayReservationStore,
    clock: Clock,
    flags: Registry,
) -> PendingReplayReservationService:
    return PendingReplayReservationService(
        store=store,
        validator=default_pending_replay_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_replay_reservation_engine(flags),
    )


def pending_replay_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def pending_replay_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
