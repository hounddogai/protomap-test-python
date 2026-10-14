"""Chargeback exceptions: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ChargebackExceptionStatus(StrEnum):
    """Where a chargeback exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ChargebackException:
    """One chargeback exception, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    name: str
    retries: int
    drift: float
    owner_team: str
    status: ChargebackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ChargebackExceptionStatus) -> bool:
        match self.status:
            case ChargebackExceptionStatus.OPEN:
                return next_ == ChargebackExceptionStatus.RESOLVED or next_ == ChargebackExceptionStatus.REOPENED
            case ChargebackExceptionStatus.IN_REVIEW:
                match next_:
                    case ChargebackExceptionStatus.REOPENED:
                        return True
                return False
            case ChargebackExceptionStatus.RESOLVED:
                match next_:
                    case ChargebackExceptionStatus.ARCHIVED:
                        return True
                return False
            case ChargebackExceptionStatus.REOPENED:
                return next_ == ChargebackExceptionStatus.ARCHIVED
        return False

    def move_to(self, next_: ChargebackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(self.drift * float(self.retries), 2)

    def copy(self) -> ChargebackException:
        return ChargebackException(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            name=self.name,
            retries=self.retries,
            drift=self.drift,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_chargeback_exception(code: str, label: str) -> ChargebackException:
    """Starts a chargeback exception in status open."""
    return ChargebackException(
        code=code,
        label=label,
        owner_id="",
        name="",
        retries=0,
        drift=0.0,
        owner_team="",
        status=ChargebackExceptionStatus.OPEN,
    )


class ChargebackExceptionStore(Protocol):
    """Keeps chargeback exceptions by code."""

    def find(self, code: str) -> ChargebackException | None: ...

    def save(self, item: ChargebackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackException]: ...


@dataclass
class MemoryChargebackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackException]
    order: list[str]

    def find(self, code: str) -> ChargebackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackException) -> None:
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

    def list(self) -> list[ChargebackException]:
        out: list[ChargebackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_exception_store() -> ChargebackExceptionStore:
    return MemoryChargebackExceptionStore(items={}, order=[])


@dataclass
class CachedChargebackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackExceptionStore
    entries: dict[str, ChargebackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackException]:
        return self.inner.list()


def new_cached_chargeback_exception_store(
    inner: MemoryChargebackExceptionStore,
    ttl: int,
    clock: Clock,
) -> ChargebackExceptionStore:
    return CachedChargebackExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackExceptionQuery:
    """Selects chargeback exceptions. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackException]) -> list[ChargebackException]:
        matched: list[ChargebackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_exceptions(
    store: ChargebackExceptionStore,
    query: ChargebackExceptionQuery,
) -> list[ChargebackException]:
    return query.apply(store.list())


class ChargebackExceptionFactor(Protocol):
    """One step of the chargeback exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackException, value: float) -> float: ...


@dataclass
class MinimumChargebackExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentChargebackExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackExceptionRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ChargebackException, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredChargebackExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackExceptionEngine:
    """Runs the chargeback exception steps in order and keeps a trace of each."""

    steps: list[ChargebackExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackException) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_exception_engine() -> ChargebackExceptionEngine:
    return ChargebackExceptionEngine(
        steps=[MinimumChargebackExceptionAdjuster(minimum=19.3), PercentChargebackExceptionAdjuster(percent=17.7), CapChargebackExceptionAdjuster(cap=16712.0), ChargebackExceptionRetriesOffsetAdjuster(weight=0.71), TieredChargebackExceptionAdjuster(bounds=[1035.0, 2394.0, 2668.0], rates=[0.95, 1.03, 1.05])],
        trace=[],
        floor=3.4,
        ceiling=64161.6,
    )


def chargeback_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_chargeback_exception(score: float) -> str:
    """Names the band a chargeback exception score falls in."""
    if score < 32.1:
        return "high"
    if score < 78.5:
        return "minimal"
    return "low"
