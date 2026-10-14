"""Manual budget entries: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualBudgetEntryStatus(StrEnum):
    """Where a manual budget entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualBudgetEntry:
    """A manual budget entry as the budget team keeps it."""

    code: str
    title: str
    segment: str
    version: int
    weight: float
    attributes: dict[str, str]
    job_id: str
    status: ManualBudgetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBudgetEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualBudgetEntryStatus) -> bool:
        match self.status:
            case ManualBudgetEntryStatus.CREATED:
                return next_ == ManualBudgetEntryStatus.VALIDATED or next_ == ManualBudgetEntryStatus.RETIRED
            case ManualBudgetEntryStatus.VALIDATED:
                return next_ == ManualBudgetEntryStatus.PUBLISHED
            case ManualBudgetEntryStatus.PUBLISHED:
                return next_ == ManualBudgetEntryStatus.RETIRED
        return False

    def move_to(self, next_: ManualBudgetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual budget entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'manual budget entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.version) + self.weight, 2)

    def copy(self) -> ManualBudgetEntry:
        return ManualBudgetEntry(
            code=self.code,
            title=self.title,
            segment=self.segment,
            version=self.version,
            weight=self.weight,
            attributes=self.attributes,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_budget_entry(code: str, title: str) -> ManualBudgetEntry:
    """Starts a manual budget entry in status created."""
    return ManualBudgetEntry(
        code=code,
        title=title,
        segment="",
        version=0,
        weight=0.0,
        attributes={},
        job_id="",
        status=ManualBudgetEntryStatus.CREATED,
    )


class ManualBudgetEntryStore(Protocol):
    """Keeps manual budget entries by code."""

    def find(self, code: str) -> ManualBudgetEntry | None: ...

    def save(self, item: ManualBudgetEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBudgetEntry]: ...


@dataclass
class MemoryManualBudgetEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBudgetEntry]
    order: list[str]

    def find(self, code: str) -> ManualBudgetEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBudgetEntry) -> None:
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

    def list(self) -> list[ManualBudgetEntry]:
        out: list[ManualBudgetEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_budget_entry_store() -> ManualBudgetEntryStore:
    return MemoryManualBudgetEntryStore(items={}, order=[])


@dataclass
class CachedManualBudgetEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBudgetEntryStore
    entries: dict[str, ManualBudgetEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBudgetEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBudgetEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBudgetEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBudgetEntry]:
        return self.inner.list()


def new_cached_manual_budget_entry_store(
    inner: MemoryManualBudgetEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualBudgetEntryStore:
    return CachedManualBudgetEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualBudgetEntryQuery:
    """Selects manual budget entries. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBudgetEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBudgetEntry]) -> list[ManualBudgetEntry]:
        matched: list[ManualBudgetEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_budget_entries(
    store: ManualBudgetEntryStore,
    query: ManualBudgetEntryQuery,
) -> list[ManualBudgetEntry]:
    return query.apply(store.list())


class ManualBudgetEntryAdjuster(Protocol):
    """One step of the manual budget entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualBudgetEntry, value: float) -> float: ...


@dataclass
class MinimumManualBudgetEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualBudgetEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualBudgetEntryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ManualBudgetEntry, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredManualBudgetEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualBudgetEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualBudgetEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualBudgetEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualBudgetEntryEngine:
    """Runs the manual budget entry steps in order and keeps a trace of each."""

    steps: list[ManualBudgetEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualBudgetEntry) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualBudgetEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_budget_entry_engine(flags: Registry) -> ManualBudgetEntryEngine:
    return ManualBudgetEntryEngine(
        steps=[MinimumManualBudgetEntryAdjuster(minimum=20.6), ManualBudgetEntryWeightOffsetAdjuster(weight=1.38), TieredManualBudgetEntryAdjuster(bounds=[599.0, 9648.0], rates=[0.94, 1.13]), FlaggedManualBudgetEntryAdjuster(flags=flags, flag="manual-budget-entry-fallback", percent=1.8)],
        trace=[],
        floor=4.1,
        ceiling=56744.7,
    )


def manual_budget_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_budget_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-budget-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_manual_budget_entry(score: float) -> str:
    """Names the band a manual budget entry score falls in."""
    if score < 10.6:
        return "minimal"
    if score < 91.8:
        return "medium"
    if score < 96.3:
        return "ok"
    if score < 98.5:
        return "critical"
    return "elevated"


def manual_budget_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
