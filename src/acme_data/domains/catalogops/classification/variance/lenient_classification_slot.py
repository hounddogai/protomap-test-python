"""Lenient classification slots: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientClassificationSlotStatus(StrEnum):
    """Where a lenient classification slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientClassificationSlot:
    """A lenient classification slot. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    accuracy: float
    score: float
    feature_name: str
    row_count: int
    status: LenientClassificationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientClassificationSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientClassificationSlotStatus) -> bool:
        match self.status:
            case LenientClassificationSlotStatus.PLANNED:
                return next_ == LenientClassificationSlotStatus.IN_PROGRESS
            case LenientClassificationSlotStatus.SCHEDULED:
                return next_ == LenientClassificationSlotStatus.CANCELLED
            case LenientClassificationSlotStatus.IN_PROGRESS:
                return next_ == LenientClassificationSlotStatus.COMPLETED
            case LenientClassificationSlotStatus.COMPLETED:
                return next_ == LenientClassificationSlotStatus.CANCELLED
        return False

    def move_to(self, next_: LenientClassificationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient classification slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient classification slot'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.row_count) * float(self.sequence), 2)

    def copy(self) -> LenientClassificationSlot:
        return LenientClassificationSlot(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            accuracy=self.accuracy,
            score=self.score,
            feature_name=self.feature_name,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_classification_slot(code: str, title: str) -> LenientClassificationSlot:
    """Starts a lenient classification slot in status planned."""
    return LenientClassificationSlot(
        code=code,
        title=title,
        sequence=0,
        accuracy=0.0,
        score=0.0,
        feature_name="",
        row_count=0,
        status=LenientClassificationSlotStatus.PLANNED,
    )


class LenientClassificationSlotStore(Protocol):
    """Keeps lenient classification slots by code."""

    def find(self, code: str) -> LenientClassificationSlot | None: ...

    def save(self, item: LenientClassificationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientClassificationSlot]: ...


@dataclass
class MemoryLenientClassificationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientClassificationSlot]
    order: list[str]

    def find(self, code: str) -> LenientClassificationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientClassificationSlot) -> None:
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

    def list(self) -> list[LenientClassificationSlot]:
        out: list[LenientClassificationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_classification_slot_store() -> LenientClassificationSlotStore:
    return MemoryLenientClassificationSlotStore(items={}, order=[])


@dataclass
class CachedLenientClassificationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientClassificationSlotStore
    entries: dict[str, LenientClassificationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientClassificationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientClassificationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientClassificationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientClassificationSlot]:
        return self.inner.list()


def new_cached_lenient_classification_slot_store(
    inner: MemoryLenientClassificationSlotStore,
    ttl: int,
    clock: Clock,
) -> LenientClassificationSlotStore:
    return CachedLenientClassificationSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientClassificationSlotQuery:
    """Selects lenient classification slots. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientClassificationSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientClassificationSlot]) -> list[LenientClassificationSlot]:
        matched: list[LenientClassificationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_classification_slots(
    store: LenientClassificationSlotStore,
    query: LenientClassificationSlotQuery,
) -> list[LenientClassificationSlot]:
    return query.apply(store.list())


class LenientClassificationSlotStep(Protocol):
    """One step of the lenient classification slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientClassificationSlot, value: float) -> float: ...


@dataclass
class PercentLenientClassificationSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientClassificationSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientClassificationSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientClassificationSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientClassificationSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientClassificationSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleLenientClassificationSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientClassificationSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientClassificationSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientClassificationSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientClassificationSlotEngine:
    """Runs the lenient classification slot steps in order and keeps a trace of each."""

    steps: list[LenientClassificationSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientClassificationSlot) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientClassificationSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_classification_slot_engine(flags: Registry) -> LenientClassificationSlotEngine:
    return LenientClassificationSlotEngine(
        steps=[PercentLenientClassificationSlotAdjuster(percent=15.8), FlaggedLenientClassificationSlotAdjuster(flags=flags, flag="lenient-classification-slot-primary", percent=-1.0), RoundingLenientClassificationSlotAdjuster(step=0.05), TitleLenientClassificationSlotAdjuster(factors={"retail": 0.99, "online": 1.06, "south": 0.91}), CapLenientClassificationSlotAdjuster(cap=23292.0)],
        trace=[],
        floor=1.4,
        ceiling=91486.1,
    )


@dataclass
class LenientClassificationSlotReport:
    """Totals of lenient classification slots by title."""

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


def build_lenient_classification_slot_report(
    title: str,
    items: list[LenientClassificationSlot],
    clock: Clock,
) -> LenientClassificationSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientClassificationSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_classification_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_lenient_classification_slot_code(code: str) -> str:
    """Puts a lenient classification slot code in its canonical LCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCS-"):
        return clean
    return f"LCS-{clean.replace(' ', '-')}"


def probe_lenient_classification_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-classification-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
