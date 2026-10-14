"""Primary topic reservations: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryTopicReservationStatus(StrEnum):
    """Where a primary topic reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryTopicReservation:
    """A primary topic reservation as the topic team keeps it."""

    code: str
    label: str
    revision: int
    window_days: int
    owner_id: str
    ceiling: float
    threshold: float
    timezone: str
    approved: bool
    limit: int
    discount: float
    status: PrimaryTopicReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTopicReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTopicReservationStatus) -> bool:
        match self.status:
            case PrimaryTopicReservationStatus.NEW:
                return next_ == PrimaryTopicReservationStatus.QUEUED or next_ == PrimaryTopicReservationStatus.FAILED
            case PrimaryTopicReservationStatus.QUEUED:
                match next_:
                    case PrimaryTopicReservationStatus.RUNNING | PrimaryTopicReservationStatus.FAILED:
                        return True
                return False
            case PrimaryTopicReservationStatus.RUNNING:
                match next_:
                    case PrimaryTopicReservationStatus.DONE:
                        return True
                return False
            case PrimaryTopicReservationStatus.DONE:
                match next_:
                    case PrimaryTopicReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTopicReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary topic reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'primary topic reservation'} {self.code}"

    def projected_total(self) -> float:
        return round(self.discount * float(self.revision), 2)

    def copy(self) -> PrimaryTopicReservation:
        return PrimaryTopicReservation(
            code=self.code,
            label=self.label,
            revision=self.revision,
            window_days=self.window_days,
            owner_id=self.owner_id,
            ceiling=self.ceiling,
            threshold=self.threshold,
            timezone=self.timezone,
            approved=self.approved,
            limit=self.limit,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_topic_reservation(code: str, label: str) -> PrimaryTopicReservation:
    """Starts a primary topic reservation in status new."""
    return PrimaryTopicReservation(
        code=code,
        label=label,
        revision=0,
        window_days=0,
        owner_id="",
        ceiling=0.0,
        threshold=0.0,
        timezone="",
        approved=False,
        limit=0,
        discount=0.0,
        status=PrimaryTopicReservationStatus.NEW,
    )


class PrimaryTopicReservationStore(Protocol):
    """Keeps primary topic reservations by code."""

    def find(self, code: str) -> PrimaryTopicReservation | None: ...

    def save(self, item: PrimaryTopicReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTopicReservation]: ...


@dataclass
class MemoryPrimaryTopicReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTopicReservation]
    order: list[str]

    def find(self, code: str) -> PrimaryTopicReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTopicReservation) -> None:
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

    def list(self) -> list[PrimaryTopicReservation]:
        out: list[PrimaryTopicReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_topic_reservation_store() -> PrimaryTopicReservationStore:
    return MemoryPrimaryTopicReservationStore(items={}, order=[])


@dataclass
class CachedPrimaryTopicReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTopicReservationStore
    entries: dict[str, PrimaryTopicReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTopicReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTopicReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTopicReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTopicReservation]:
        return self.inner.list()


def new_cached_primary_topic_reservation_store(
    inner: MemoryPrimaryTopicReservationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTopicReservationStore:
    return CachedPrimaryTopicReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTopicReservationQuery:
    """Selects primary topic reservations. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTopicReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTopicReservation]) -> list[PrimaryTopicReservation]:
        matched: list[PrimaryTopicReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_topic_reservations(
    store: PrimaryTopicReservationStore,
    query: PrimaryTopicReservationQuery,
) -> list[PrimaryTopicReservation]:
    return query.apply(store.list())


class PrimaryTopicReservationFactor(Protocol):
    """One step of the primary topic reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTopicReservation, value: float) -> float: ...


@dataclass
class TieredPrimaryTopicReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTopicReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryTopicReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryTopicReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryTopicReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTopicReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryTopicReservationEngine:
    """Runs the primary topic reservation steps in order and keeps a trace of each."""

    steps: list[PrimaryTopicReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryTopicReservation) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[PrimaryTopicReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_topic_reservation_engine() -> PrimaryTopicReservationEngine:
    return PrimaryTopicReservationEngine(
        steps=[TieredPrimaryTopicReservationAdjuster(bounds=[4103.0, 8246.0], rates=[1.19, 0.8]), CapPrimaryTopicReservationAdjuster(cap=25502.0), RoundingPrimaryTopicReservationAdjuster(step=0.5)],
        trace=[],
        floor=3.7,
        ceiling=73193.1,
    )


@dataclass
class PrimaryTopicReservationView:
    """How screens and exports show a primary topic reservation."""

    code: str
    label: str
    revision: str
    window_days: str
    owner_id_text: str
    ceiling_text: str
    threshold: str
    timezone: str
    approved: str
    limit: str
    discount: str
    status_label: str


def to_primary_topic_reservation_view(item: PrimaryTopicReservation) -> PrimaryTopicReservationView:
    return PrimaryTopicReservationView(
        code=truncate(item.code, 64),
        label=item.label,
        revision=str(item.revision),
        window_days=str(item.window_days),
        owner_id_text=truncate(item.owner_id, 80),
        ceiling_text=format(item.ceiling, ".2f"),
        threshold=format(item.threshold, ".2f"),
        timezone=item.timezone,
        approved=f"{item.approved}",
        limit=str(item.limit),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_topic_reservation_views(items: list[PrimaryTopicReservation]) -> list[PrimaryTopicReservationView]:
    views: list[PrimaryTopicReservationView] = []
    for item in items:
        views.append(to_primary_topic_reservation_view(item))
    return views


def sum_primary_topic_reservation_view(view: PrimaryTopicReservationView) -> float:
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_revision) + float(parsed_window_days) + parsed_ceiling


def probe_primary_topic_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-topic-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_topic_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_topic_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88319.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88319.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_topic_reservation_code(code: str) -> str:
    """Puts a primary topic reservation code in its canonical PTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTR-"):
        return clean
    return f"PTR-{clean.replace(' ', '-')}"
