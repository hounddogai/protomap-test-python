"""Dead letter ledgers: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DeadLetterLedgerStatus(StrEnum):
    """Where a dead letter ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterLedger:
    """A dead letter ledger as the dead letter team keeps it."""

    code: str
    title: str
    maximum: float
    owner_id: str
    budget: float
    floor_value: float
    grace_days: int
    status: DeadLetterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterLedgerStatus) -> bool:
        match self.status:
            case DeadLetterLedgerStatus.IDLE:
                return next_ == DeadLetterLedgerStatus.WARMING
            case DeadLetterLedgerStatus.WARMING:
                return next_ == DeadLetterLedgerStatus.DRAINING or next_ == DeadLetterLedgerStatus.STOPPED
            case DeadLetterLedgerStatus.READY:
                match next_:
                    case DeadLetterLedgerStatus.DRAINING:
                        return True
                return False
            case DeadLetterLedgerStatus.DRAINING:
                match next_:
                    case DeadLetterLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.grace_days) + self.maximum, 2)

    def copy(self) -> DeadLetterLedger:
        return DeadLetterLedger(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            owner_id=self.owner_id,
            budget=self.budget,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_ledger(code: str, title: str) -> DeadLetterLedger:
    """Starts a dead letter ledger in status idle."""
    return DeadLetterLedger(
        code=code,
        title=title,
        maximum=0.0,
        owner_id="",
        budget=0.0,
        floor_value=0.0,
        grace_days=0,
        status=DeadLetterLedgerStatus.IDLE,
    )


class DeadLetterLedgerStore(Protocol):
    """Keeps dead letter ledgers by code."""

    def find(self, code: str) -> DeadLetterLedger | None: ...

    def save(self, item: DeadLetterLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterLedger]: ...


@dataclass
class MemoryDeadLetterLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterLedger]
    order: list[str]

    def find(self, code: str) -> DeadLetterLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterLedger) -> None:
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

    def list(self) -> list[DeadLetterLedger]:
        out: list[DeadLetterLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_ledger_store() -> DeadLetterLedgerStore:
    return MemoryDeadLetterLedgerStore(items={}, order=[])


@dataclass
class CachedDeadLetterLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterLedgerStore
    entries: dict[str, DeadLetterLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterLedger]:
        return self.inner.list()


def new_cached_dead_letter_ledger_store(
    inner: MemoryDeadLetterLedgerStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterLedgerStore:
    return CachedDeadLetterLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterLedgerQuery:
    """Selects dead letter ledgers. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterLedger]) -> list[DeadLetterLedger]:
        matched: list[DeadLetterLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_ledgers(store: DeadLetterLedgerStore, query: DeadLetterLedgerQuery) -> list[DeadLetterLedger]:
    return query.apply(store.list())


class DeadLetterLedgerModifier(Protocol):
    """One step of the dead letter ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterLedger, value: float) -> float: ...


@dataclass
class RoundingDeadLetterLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeadLetterLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDeadLetterLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeadLetterLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeadLetterLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeadLetterLedgerEngine:
    """Runs the dead letter ledger steps in order and keeps a trace of each."""

    steps: list[DeadLetterLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterLedger) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_ledger_engine(flags: Registry) -> DeadLetterLedgerEngine:
    return DeadLetterLedgerEngine(
        steps=[RoundingDeadLetterLedgerAdjuster(step=1.0), FlaggedDeadLetterLedgerAdjuster(flags=flags, flag="dead-letter-ledger-batched", percent=5.5), TitleDeadLetterLedgerAdjuster(factors={"online": 1.29, "east": 0.7}), PercentDeadLetterLedgerAdjuster(percent=11.7)],
        trace=[],
        floor=0.6,
        ceiling=81607.0,
    )


def dead_letter_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def dead_letter_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_dead_letter_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_dead_letter_ledger(score: float) -> str:
    """Names the band a dead letter ledger score falls in."""
    if score < 9.5:
        return "low"
    if score < 76.2:
        return "critical"
    return "medium"
