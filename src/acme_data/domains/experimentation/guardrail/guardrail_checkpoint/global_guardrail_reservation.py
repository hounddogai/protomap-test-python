"""Global guardrail reservations: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalGuardrailReservationStatus(StrEnum):
    """Where a global guardrail reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalGuardrailReservation:
    """One global guardrail reservation, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    job_id: str
    currency: str
    quantity: int
    floor_value: float
    channel: str
    status: GlobalGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailReservationStatus) -> bool:
        match self.status:
            case GlobalGuardrailReservationStatus.CREATED:
                return next_ == GlobalGuardrailReservationStatus.VALIDATED
            case GlobalGuardrailReservationStatus.VALIDATED:
                return next_ == GlobalGuardrailReservationStatus.PUBLISHED or next_ == GlobalGuardrailReservationStatus.RETIRED
            case GlobalGuardrailReservationStatus.PUBLISHED:
                match next_:
                    case GlobalGuardrailReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.quantity) * self.floor_value, 2)

    def copy(self) -> GlobalGuardrailReservation:
        return GlobalGuardrailReservation(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            currency=self.currency,
            quantity=self.quantity,
            floor_value=self.floor_value,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_guardrail_reservation(code: str, name: str) -> GlobalGuardrailReservation:
    """Starts a global guardrail reservation in status created."""
    return GlobalGuardrailReservation(
        code=code,
        name=name,
        dataset_id="",
        job_id="",
        currency="",
        quantity=0,
        floor_value=0.0,
        channel="",
        status=GlobalGuardrailReservationStatus.CREATED,
    )


class GlobalGuardrailReservationStore(Protocol):
    """Keeps global guardrail reservations by code."""

    def find(self, code: str) -> GlobalGuardrailReservation | None: ...

    def save(self, item: GlobalGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGuardrailReservation]: ...


@dataclass
class MemoryGlobalGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> GlobalGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGuardrailReservation) -> None:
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

    def list(self) -> list[GlobalGuardrailReservation]:
        out: list[GlobalGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_guardrail_reservation_store() -> GlobalGuardrailReservationStore:
    return MemoryGlobalGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedGlobalGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGuardrailReservationStore
    entries: dict[str, GlobalGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGuardrailReservation]:
        return self.inner.list()


def new_cached_global_guardrail_reservation_store(
    inner: MemoryGlobalGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> GlobalGuardrailReservationStore:
    return CachedGlobalGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGuardrailReservationQuery:
    """Selects global guardrail reservations. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGuardrailReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGuardrailReservation]) -> list[GlobalGuardrailReservation]:
        matched: list[GlobalGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_guardrail_reservations(
    store: GlobalGuardrailReservationStore,
    query: GlobalGuardrailReservationQuery,
) -> list[GlobalGuardrailReservation]:
    return query.apply(store.list())


class GlobalGuardrailReservationAdjuster(Protocol):
    """One step of the global guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGuardrailReservation, value: float) -> float: ...


@dataclass
class PercentGlobalGuardrailReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalGuardrailReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalGuardrailReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGuardrailReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalGuardrailReservationEngine:
    """Runs the global guardrail reservation steps in order and keeps a trace of each."""

    steps: list[GlobalGuardrailReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalGuardrailReservation) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_guardrail_reservation_engine(flags: Registry) -> GlobalGuardrailReservationEngine:
    return GlobalGuardrailReservationEngine(
        steps=[PercentGlobalGuardrailReservationAdjuster(percent=8.2), TieredGlobalGuardrailReservationAdjuster(bounds=[3387.0, 4133.0], rates=[1.17, 1.14]), FlaggedGlobalGuardrailReservationAdjuster(flags=flags, flag="global-guardrail-reservation-manual", percent=6.5)],
        trace=[],
        floor=3.2,
        ceiling=16221.3,
    )


@dataclass
class GlobalGuardrailReservationReport:
    """Totals of global guardrail reservations by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_guardrail_reservation_report(
    title: str,
    items: list[GlobalGuardrailReservation],
    clock: Clock,
) -> GlobalGuardrailReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalGuardrailReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_guardrail_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_global_guardrail_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-guardrail-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
