"""Primary quarantine mappings: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryQuarantineMappingStatus(StrEnum):
    """Where a primary quarantine mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryQuarantineMapping:
    """A primary quarantine mapping. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    quantity: int
    window_days: int
    revision: int
    country: str
    currency: str
    status: PrimaryQuarantineMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQuarantineMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQuarantineMappingStatus) -> bool:
        match self.status:
            case PrimaryQuarantineMappingStatus.DRAFT:
                return next_ == PrimaryQuarantineMappingStatus.CLOSED
            case PrimaryQuarantineMappingStatus.PENDING:
                return next_ == PrimaryQuarantineMappingStatus.ACTIVE
            case PrimaryQuarantineMappingStatus.ACTIVE:
                match next_:
                    case PrimaryQuarantineMappingStatus.SUSPENDED | PrimaryQuarantineMappingStatus.CLOSED:
                        return True
                return False
            case PrimaryQuarantineMappingStatus.SUSPENDED:
                return next_ == PrimaryQuarantineMappingStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryQuarantineMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary quarantine mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'primary quarantine mapping'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) * float(self.window_days), 2)

    def copy(self) -> PrimaryQuarantineMapping:
        return PrimaryQuarantineMapping(
            code=self.code,
            title=self.title,
            rate=self.rate,
            quantity=self.quantity,
            window_days=self.window_days,
            revision=self.revision,
            country=self.country,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_quarantine_mapping(code: str, title: str) -> PrimaryQuarantineMapping:
    """Starts a primary quarantine mapping in status draft."""
    return PrimaryQuarantineMapping(
        code=code,
        title=title,
        rate=0.0,
        quantity=0,
        window_days=0,
        revision=0,
        country="",
        currency="",
        status=PrimaryQuarantineMappingStatus.DRAFT,
    )


class PrimaryQuarantineMappingStore(Protocol):
    """Keeps primary quarantine mappings by code."""

    def find(self, code: str) -> PrimaryQuarantineMapping | None: ...

    def save(self, item: PrimaryQuarantineMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQuarantineMapping]: ...


@dataclass
class MemoryPrimaryQuarantineMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQuarantineMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryQuarantineMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQuarantineMapping) -> None:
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

    def list(self) -> list[PrimaryQuarantineMapping]:
        out: list[PrimaryQuarantineMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_quarantine_mapping_store() -> PrimaryQuarantineMappingStore:
    return MemoryPrimaryQuarantineMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryQuarantineMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQuarantineMappingStore
    entries: dict[str, PrimaryQuarantineMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQuarantineMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQuarantineMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQuarantineMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQuarantineMapping]:
        return self.inner.list()


def new_cached_primary_quarantine_mapping_store(
    inner: MemoryPrimaryQuarantineMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQuarantineMappingStore:
    return CachedPrimaryQuarantineMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQuarantineMappingQuery:
    """Selects primary quarantine mappings. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQuarantineMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQuarantineMapping]) -> list[PrimaryQuarantineMapping]:
        matched: list[PrimaryQuarantineMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_quarantine_mappings(
    store: PrimaryQuarantineMappingStore,
    query: PrimaryQuarantineMappingQuery,
) -> list[PrimaryQuarantineMapping]:
    return query.apply(store.list())


class PrimaryQuarantineMappingFactor(Protocol):
    """One step of the primary quarantine mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQuarantineMapping, value: float) -> float: ...


@dataclass
class CountryPrimaryQuarantineMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PrimaryQuarantineMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryQuarantineMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryQuarantineMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryQuarantineMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryQuarantineMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryQuarantineMappingEngine:
    """Runs the primary quarantine mapping steps in order and keeps a trace of each."""

    steps: list[PrimaryQuarantineMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryQuarantineMapping) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[PrimaryQuarantineMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_quarantine_mapping_engine(flags: Registry) -> PrimaryQuarantineMappingEngine:
    return PrimaryQuarantineMappingEngine(
        steps=[CountryPrimaryQuarantineMappingAdjuster(factors={"west": 0.89}), FlaggedPrimaryQuarantineMappingAdjuster(flags=flags, flag="primary-quarantine-mapping-capped", percent=8.4), CapPrimaryQuarantineMappingAdjuster(cap=46726.0)],
        trace=[],
        floor=1.1,
        ceiling=7046.7,
    )


def probe_primary_quarantine_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-quarantine-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_quarantine_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73185.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73185.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_quarantine_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 3.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_quarantine_mapping(score: float) -> str:
    """Names the band a primary quarantine mapping score falls in."""
    if score < 36.1:
        return "low"
    if score < 47.9:
        return "medium"
    if score < 87.3:
        return "high"
    return "elevated"
