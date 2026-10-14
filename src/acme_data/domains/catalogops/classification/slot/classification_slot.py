"""Classification slots: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationSlotStatus(StrEnum):
    """Where a classification slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ClassificationSlot:
    """A classification slot. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    ends_at: int
    attributes: dict[str, str]
    owner_id: str
    category: str
    status: ClassificationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ClassificationSlotStatus) -> bool:
        match self.status:
            case ClassificationSlotStatus.IDLE:
                return next_ == ClassificationSlotStatus.WARMING or next_ == ClassificationSlotStatus.STOPPED
            case ClassificationSlotStatus.WARMING:
                match next_:
                    case ClassificationSlotStatus.DRAINING | ClassificationSlotStatus.STOPPED:
                        return True
                return False
            case ClassificationSlotStatus.READY:
                match next_:
                    case ClassificationSlotStatus.STOPPED:
                        return True
                return False
            case ClassificationSlotStatus.DRAINING:
                match next_:
                    case ClassificationSlotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> ClassificationSlot:
        return ClassificationSlot(
            code=self.code,
            title=self.title,
            partition=self.partition,
            ends_at=self.ends_at,
            attributes=self.attributes,
            owner_id=self.owner_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_classification_slot(code: str, title: str) -> ClassificationSlot:
    """Starts a classification slot in status idle."""
    return ClassificationSlot(
        code=code,
        title=title,
        partition="",
        ends_at=0,
        attributes={},
        owner_id="",
        category="",
        status=ClassificationSlotStatus.IDLE,
    )


class ClassificationSlotStore(Protocol):
    """Keeps classification slots by code."""

    def find(self, code: str) -> ClassificationSlot | None: ...

    def save(self, item: ClassificationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationSlot]: ...


@dataclass
class MemoryClassificationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationSlot]
    order: list[str]

    def find(self, code: str) -> ClassificationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationSlot) -> None:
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

    def list(self) -> list[ClassificationSlot]:
        out: list[ClassificationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_slot_store() -> ClassificationSlotStore:
    return MemoryClassificationSlotStore(items={}, order=[])


@dataclass
class CachedClassificationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationSlotStore
    entries: dict[str, ClassificationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationSlot]:
        return self.inner.list()


def new_cached_classification_slot_store(
    inner: MemoryClassificationSlotStore,
    ttl: int,
    clock: Clock,
) -> ClassificationSlotStore:
    return CachedClassificationSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationSlotQuery:
    """Selects classification slots. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationSlot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationSlot]) -> list[ClassificationSlot]:
        matched: list[ClassificationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_slots(
    store: ClassificationSlotStore,
    query: ClassificationSlotQuery,
) -> list[ClassificationSlot]:
    return query.apply(store.list())


class ClassificationSlotStep(Protocol):
    """One step of the classification slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationSlot, value: float) -> float: ...


@dataclass
class CategoryClassificationSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ClassificationSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingClassificationSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedClassificationSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredClassificationSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationSlotEngine:
    """Runs the classification slot steps in order and keeps a trace of each."""

    steps: list[ClassificationSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ClassificationSlot) -> float:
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

    def evaluate_all(self, items: list[ClassificationSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_classification_slot_engine(flags: Registry) -> ClassificationSlotEngine:
    return ClassificationSlotEngine(
        steps=[CategoryClassificationSlotAdjuster(factors={"central": 1.09}), RoundingClassificationSlotAdjuster(step=1.0), FlaggedClassificationSlotAdjuster(flags=flags, flag="classification-slot-regional", percent=8.1), MinimumClassificationSlotAdjuster(minimum=24.2), TieredClassificationSlotAdjuster(bounds=[4505.0, 8865.0], rates=[0.96, 0.89])],
        trace=[],
        floor=1.5,
        ceiling=46021.3,
    )


@dataclass
class ClassificationSlotReport:
    """Totals of classification slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_classification_slot_report(
    title: str,
    items: list[ClassificationSlot],
    clock: Clock,
) -> ClassificationSlotReport:
    groups: dict[str, list[ClassificationSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ClassificationSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_classification_slot(score: float) -> str:
    """Names the band a classification slot score falls in."""
    if score < 73.5:
        return "critical"
    if score < 74.8:
        return "medium"
    if score < 87.3:
        return "high"
    if score < 97.8:
        return "ok"
    return "low"


def normalize_classification_slot_code(code: str) -> str:
    """Puts a classification slot code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def classification_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
