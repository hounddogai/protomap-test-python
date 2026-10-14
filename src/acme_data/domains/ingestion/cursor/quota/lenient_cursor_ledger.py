"""Lenient cursor ledgers: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientCursorLedgerStatus(StrEnum):
    """Where a lenient cursor ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCursorLedger:
    """The record of a lenient cursor ledger and its current status."""

    code: str
    title: str
    amount: float
    segment: str
    capacity: int
    batch_size: int
    status: LenientCursorLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCursorLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCursorLedgerStatus) -> bool:
        match self.status:
            case LenientCursorLedgerStatus.CREATED:
                return next_ == LenientCursorLedgerStatus.VALIDATED
            case LenientCursorLedgerStatus.VALIDATED:
                match next_:
                    case LenientCursorLedgerStatus.PUBLISHED | LenientCursorLedgerStatus.RETIRED:
                        return True
                return False
            case LenientCursorLedgerStatus.PUBLISHED:
                return next_ == LenientCursorLedgerStatus.RETIRED
        return False

    def move_to(self, next_: LenientCursorLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cursor ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) + float(self.batch_size), 2)

    def copy(self) -> LenientCursorLedger:
        return LenientCursorLedger(
            code=self.code,
            title=self.title,
            amount=self.amount,
            segment=self.segment,
            capacity=self.capacity,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_cursor_ledger(code: str, title: str) -> LenientCursorLedger:
    """Starts a lenient cursor ledger in status created."""
    return LenientCursorLedger(
        code=code,
        title=title,
        amount=0.0,
        segment="",
        capacity=0,
        batch_size=0,
        status=LenientCursorLedgerStatus.CREATED,
    )


class LenientCursorLedgerStore(Protocol):
    """Keeps lenient cursor ledgers by code."""

    def find(self, code: str) -> LenientCursorLedger | None: ...

    def save(self, item: LenientCursorLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCursorLedger]: ...


@dataclass
class MemoryLenientCursorLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCursorLedger]
    order: list[str]

    def find(self, code: str) -> LenientCursorLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCursorLedger) -> None:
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

    def list(self) -> list[LenientCursorLedger]:
        out: list[LenientCursorLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cursor_ledger_store() -> LenientCursorLedgerStore:
    return MemoryLenientCursorLedgerStore(items={}, order=[])


@dataclass
class CachedLenientCursorLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCursorLedgerStore
    entries: dict[str, LenientCursorLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCursorLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCursorLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCursorLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCursorLedger]:
        return self.inner.list()


def new_cached_lenient_cursor_ledger_store(
    inner: MemoryLenientCursorLedgerStore,
    ttl: int,
    clock: Clock,
) -> LenientCursorLedgerStore:
    return CachedLenientCursorLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCursorLedgerQuery:
    """Selects lenient cursor ledgers. Empty fields match all."""

    segment: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCursorLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCursorLedger]) -> list[LenientCursorLedger]:
        matched: list[LenientCursorLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cursor_ledgers(
    store: LenientCursorLedgerStore,
    query: LenientCursorLedgerQuery,
) -> list[LenientCursorLedger]:
    return query.apply(store.list())


class LenientCursorLedgerFactor(Protocol):
    """One step of the lenient cursor ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCursorLedger, value: float) -> float: ...


@dataclass
class RoundingLenientCursorLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientCursorLedgerCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredLenientCursorLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientCursorLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientCursorLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentLenientCursorLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientCursorLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientCursorLedgerEngine:
    """Runs the lenient cursor ledger steps in order and keeps a trace of each."""

    steps: list[LenientCursorLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientCursorLedger) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientCursorLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_cursor_ledger_engine() -> LenientCursorLedgerEngine:
    return LenientCursorLedgerEngine(
        steps=[RoundingLenientCursorLedgerAdjuster(step=0.5), LenientCursorLedgerCapacityOffsetAdjuster(weight=0.77), TieredLenientCursorLedgerAdjuster(bounds=[6604.0, 6647.0, 8877.0], rates=[1.02, 1.02, 0.9]), PercentLenientCursorLedgerAdjuster(percent=13.4), MinimumLenientCursorLedgerAdjuster(minimum=45.5), SegmentLenientCursorLedgerAdjuster(factors={"retail": 0.93, "west": 0.94})],
        trace=[],
        floor=1.8,
        ceiling=84435.5,
    )


def lenient_cursor_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21822.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21822.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_lenient_cursor_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-cursor-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_cursor_ledger(score: float) -> str:
    """Names the band a lenient cursor ledger score falls in."""
    if score < 33.1:
        return "high"
    if score < 35.1:
        return "ok"
    if score < 80.0:
        return "watch"
    if score < 83.9:
        return "low"
    return "critical"
