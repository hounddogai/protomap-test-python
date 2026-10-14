"""Primary measure segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryMeasureSegmentStatus(StrEnum):
    """Where a primary measure segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryMeasureSegment:
    """A primary measure segment. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    score: float
    batch_size: int
    rate: float
    label: str
    status: PrimaryMeasureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMeasureSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMeasureSegmentStatus) -> bool:
        match self.status:
            case PrimaryMeasureSegmentStatus.REQUESTED:
                return next_ == PrimaryMeasureSegmentStatus.REVOKED or next_ == PrimaryMeasureSegmentStatus.EXPIRED
            case PrimaryMeasureSegmentStatus.GRANTED:
                match next_:
                    case PrimaryMeasureSegmentStatus.REVOKED:
                        return True
                return False
            case PrimaryMeasureSegmentStatus.REVOKED:
                match next_:
                    case PrimaryMeasureSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMeasureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary measure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.null_ratio - float(self.batch_size), 2)

    def copy(self) -> PrimaryMeasureSegment:
        return PrimaryMeasureSegment(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            score=self.score,
            batch_size=self.batch_size,
            rate=self.rate,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_measure_segment(code: str, name: str) -> PrimaryMeasureSegment:
    """Starts a primary measure segment in status requested."""
    return PrimaryMeasureSegment(
        code=code,
        name=name,
        null_ratio=0.0,
        score=0.0,
        batch_size=0,
        rate=0.0,
        label="",
        status=PrimaryMeasureSegmentStatus.REQUESTED,
    )


class PrimaryMeasureSegmentStore(Protocol):
    """Keeps primary measure segments by code."""

    def find(self, code: str) -> PrimaryMeasureSegment | None: ...

    def save(self, item: PrimaryMeasureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMeasureSegment]: ...


@dataclass
class MemoryPrimaryMeasureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMeasureSegment]
    order: list[str]

    def find(self, code: str) -> PrimaryMeasureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMeasureSegment) -> None:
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

    def list(self) -> list[PrimaryMeasureSegment]:
        out: list[PrimaryMeasureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_measure_segment_store() -> PrimaryMeasureSegmentStore:
    return MemoryPrimaryMeasureSegmentStore(items={}, order=[])


@dataclass
class CachedPrimaryMeasureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMeasureSegmentStore
    entries: dict[str, PrimaryMeasureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMeasureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMeasureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMeasureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMeasureSegment]:
        return self.inner.list()


def new_cached_primary_measure_segment_store(
    inner: MemoryPrimaryMeasureSegmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMeasureSegmentStore:
    return CachedPrimaryMeasureSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMeasureSegmentQuery:
    """Selects primary measure segments. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMeasureSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMeasureSegment]) -> list[PrimaryMeasureSegment]:
        matched: list[PrimaryMeasureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_measure_segments(
    store: PrimaryMeasureSegmentStore,
    query: PrimaryMeasureSegmentQuery,
) -> list[PrimaryMeasureSegment]:
    return query.apply(store.list())


class PrimaryMeasureSegmentFactor(Protocol):
    """One step of the primary measure segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float: ...


@dataclass
class RoundingPrimaryMeasureSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryMeasureSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryMeasureSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryMeasureSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryMeasureSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryMeasureSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryMeasureSegmentEngine:
    """Runs the primary measure segment steps in order and keeps a trace of each."""

    steps: list[PrimaryMeasureSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryMeasureSegment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryMeasureSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_measure_segment_engine(flags: Registry) -> PrimaryMeasureSegmentEngine:
    return PrimaryMeasureSegmentEngine(
        steps=[RoundingPrimaryMeasureSegmentAdjuster(step=0.05), TieredPrimaryMeasureSegmentAdjuster(bounds=[2317.0, 6593.0], rates=[1.08, 1.17]), FlaggedPrimaryMeasureSegmentAdjuster(flags=flags, flag="primary-measure-segment-global", percent=-5.6), MinimumPrimaryMeasureSegmentAdjuster(minimum=26.6), PercentPrimaryMeasureSegmentAdjuster(percent=5.5)],
        trace=[],
        floor=1.6,
        ceiling=7285.9,
    )


@dataclass
class PrimaryMeasureSegmentView:
    """How screens and exports show a primary measure segment."""

    code: str
    name: str
    null_ratio_text: str
    score: str
    batch_size_text: str
    rate: str
    label: str
    status_label: str


def to_primary_measure_segment_view(item: PrimaryMeasureSegment) -> PrimaryMeasureSegmentView:
    return PrimaryMeasureSegmentView(
        code=item.code,
        name=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        score=format(item.score, ".2f"),
        batch_size_text=str(item.batch_size),
        rate=format(item.rate, ".2f"),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_primary_measure_segment_views(items: list[PrimaryMeasureSegment]) -> list[PrimaryMeasureSegmentView]:
    views: list[PrimaryMeasureSegmentView] = []
    for item in items:
        views.append(to_primary_measure_segment_view(item))
    return views


def sum_primary_measure_segment_view(view: PrimaryMeasureSegmentView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_score = float(view.score)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_null_ratio + parsed_score + float(parsed_batch_size)


def primary_measure_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_primary_measure_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_primary_measure_segment_code(code: str) -> str:
    """Puts a primary measure segment code in its canonical PMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMS-"):
        return clean
    return f"PMS-{clean.replace(' ', '-')}"


def primary_measure_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5224.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5224.0:
            break
        spent += amount
        accepted += 1
    return accepted
