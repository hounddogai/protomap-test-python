"""Replay reservations: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayReservationStatus(StrEnum):
    """Where a replay reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplayReservation:
    """A replay reservation. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    sample_rate: float
    feature_name: str
    checksum: str
    threshold: float
    priority: int
    null_ratio: float
    created_at: int
    model_id: str
    status: ReplayReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplayReservationStatus) -> bool:
        match self.status:
            case ReplayReservationStatus.CREATED:
                return next_ == ReplayReservationStatus.VALIDATED
            case ReplayReservationStatus.VALIDATED:
                match next_:
                    case ReplayReservationStatus.PUBLISHED | ReplayReservationStatus.RETIRED:
                        return True
                return False
            case ReplayReservationStatus.PUBLISHED:
                match next_:
                    case ReplayReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.priority) + self.sample_rate, 2)

    def copy(self) -> ReplayReservation:
        return ReplayReservation(
            code=self.code,
            label=self.label,
            budget=self.budget,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            checksum=self.checksum,
            threshold=self.threshold,
            priority=self.priority,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_replay_reservation(code: str, label: str) -> ReplayReservation:
    """Starts a replay reservation in status created."""
    return ReplayReservation(
        code=code,
        label=label,
        budget=0.0,
        sample_rate=0.0,
        feature_name="",
        checksum="",
        threshold=0.0,
        priority=0,
        null_ratio=0.0,
        created_at=0,
        model_id="",
        status=ReplayReservationStatus.CREATED,
    )


class ReplayReservationStore(Protocol):
    """Keeps replay reservations by code."""

    def find(self, code: str) -> ReplayReservation | None: ...

    def save(self, item: ReplayReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayReservation]: ...


@dataclass
class MemoryReplayReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayReservation]
    order: list[str]

    def find(self, code: str) -> ReplayReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayReservation) -> None:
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

    def list(self) -> list[ReplayReservation]:
        out: list[ReplayReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_reservation_store() -> ReplayReservationStore:
    return MemoryReplayReservationStore(items={}, order=[])


@dataclass
class CachedReplayReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayReservationStore
    entries: dict[str, ReplayReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayReservation]:
        return self.inner.list()


def new_cached_replay_reservation_store(
    inner: MemoryReplayReservationStore,
    ttl: int,
    clock: Clock,
) -> ReplayReservationStore:
    return CachedReplayReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayReservationQuery:
    """Selects replay reservations. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayReservation]) -> list[ReplayReservation]:
        matched: list[ReplayReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_reservations(
    store: ReplayReservationStore,
    query: ReplayReservationQuery,
) -> list[ReplayReservation]:
    return query.apply(store.list())


class ReplayReservationModifier(Protocol):
    """One step of the replay reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayReservation, value: float) -> float: ...


@dataclass
class PercentReplayReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplayReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumReplayReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ReplayReservationThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ReplayReservation, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedReplayReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ReplayReservationEngine:
    """Runs the replay reservation steps in order and keeps a trace of each."""

    steps: list[ReplayReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayReservation) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ReplayReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_reservation_engine(flags: Registry) -> ReplayReservationEngine:
    return ReplayReservationEngine(
        steps=[PercentReplayReservationAdjuster(percent=-24.9), CapReplayReservationAdjuster(cap=44417.0), MinimumReplayReservationAdjuster(minimum=32.8), ReplayReservationThresholdOffsetAdjuster(weight=0.39), FlaggedReplayReservationAdjuster(flags=flags, flag="replay-reservation-capped", percent=-6.0)],
        trace=[],
        floor=4.1,
        ceiling=22539.1,
    )


@dataclass
class ReplayReservationView:
    """How screens and exports show a replay reservation."""

    code: str
    label: str
    budget_text: str
    sample_rate: str
    feature_name: str
    checksum_text: str
    threshold: str
    priority: str
    null_ratio_text: str
    created_at: str
    model_id_text: str
    status_label: str


def to_replay_reservation_view(item: ReplayReservation) -> ReplayReservationView:
    return ReplayReservationView(
        code=item.code,
        label=item.label,
        budget_text=format(item.budget, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        feature_name=item.feature_name,
        checksum_text=item.checksum,
        threshold=format(item.threshold, ".2f"),
        priority=str(item.priority),
        null_ratio_text=format(item.null_ratio, ".2f"),
        created_at=str(item.created_at),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_replay_reservation_views(items: list[ReplayReservation]) -> list[ReplayReservationView]:
    views: list[ReplayReservationView] = []
    for item in items:
        views.append(to_replay_reservation_view(item))
    return views


def sum_replay_reservation_view(view: ReplayReservationView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_threshold = float(view.threshold)
    return parsed_budget + parsed_sample_rate + parsed_threshold


@dataclass
class ReplayReservationReport:
    """Totals of replay reservations by label."""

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


def build_replay_reservation_report(
    title: str,
    items: list[ReplayReservation],
    clock: Clock,
) -> ReplayReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ReplayReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_replay_reservation(score: float) -> str:
    """Names the band a replay reservation score falls in."""
    if score < 54.6:
        return "elevated"
    if score < 79.2:
        return "ok"
    if score < 98.7:
        return "minimal"
    return "low"


def replay_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_replay_reservation_code(code: str) -> str:
    """Puts a replay reservation code in its canonical RR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RR-"):
        return clean
    return f"RR-{clean.replace(' ', '-')}"


def replay_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39030.0:
            break
        spent += amount
        accepted += 1
    return accepted
