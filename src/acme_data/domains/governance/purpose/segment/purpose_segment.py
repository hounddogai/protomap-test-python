"""Purpose segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PurposeSegmentStatus(StrEnum):
    """Where a purpose segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeSegment:
    """A purpose segment as the purpose team keeps it."""

    code: str
    label: str
    schema_version: int
    category: str
    minimum: float
    owner_id: str
    segment: str
    external_ref: str
    ends_at: int
    ceiling: float
    status: PurposeSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeSegmentStatus) -> bool:
        match self.status:
            case PurposeSegmentStatus.OPEN:
                return next_ == PurposeSegmentStatus.REOPENED
            case PurposeSegmentStatus.IN_REVIEW:
                match next_:
                    case PurposeSegmentStatus.REOPENED:
                        return True
                return False
            case PurposeSegmentStatus.RESOLVED:
                return next_ == PurposeSegmentStatus.REOPENED or next_ == PurposeSegmentStatus.ARCHIVED
            case PurposeSegmentStatus.REOPENED:
                return next_ == PurposeSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: PurposeSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.minimum - float(self.schema_version), 2)

    def copy(self) -> PurposeSegment:
        return PurposeSegment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            category=self.category,
            minimum=self.minimum,
            owner_id=self.owner_id,
            segment=self.segment,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_purpose_segment(code: str, label: str) -> PurposeSegment:
    """Starts a purpose segment in status open."""
    return PurposeSegment(
        code=code,
        label=label,
        schema_version=0,
        category="",
        minimum=0.0,
        owner_id="",
        segment="",
        external_ref="",
        ends_at=0,
        ceiling=0.0,
        status=PurposeSegmentStatus.OPEN,
    )


class PurposeSegmentStore(Protocol):
    """Keeps purpose segments by code."""

    def find(self, code: str) -> PurposeSegment | None: ...

    def save(self, item: PurposeSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeSegment]: ...


@dataclass
class MemoryPurposeSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeSegment]
    order: list[str]

    def find(self, code: str) -> PurposeSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeSegment) -> None:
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

    def list(self) -> list[PurposeSegment]:
        out: list[PurposeSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_segment_store() -> PurposeSegmentStore:
    return MemoryPurposeSegmentStore(items={}, order=[])


@dataclass
class CachedPurposeSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeSegmentStore
    entries: dict[str, PurposeSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeSegment]:
        return self.inner.list()


def new_cached_purpose_segment_store(
    inner: MemoryPurposeSegmentStore,
    ttl: int,
    clock: Clock,
) -> PurposeSegmentStore:
    return CachedPurposeSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeSegmentQuery:
    """Selects purpose segments. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeSegment]) -> list[PurposeSegment]:
        matched: list[PurposeSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_segments(store: PurposeSegmentStore, query: PurposeSegmentQuery) -> list[PurposeSegment]:
    return query.apply(store.list())


class PurposeSegmentAdjuster(Protocol):
    """One step of the purpose segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeSegment, value: float) -> float: ...


@dataclass
class MinimumPurposeSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryPurposeSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PurposeSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPurposeSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPurposeSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeSegmentEngine:
    """Runs the purpose segment steps in order and keeps a trace of each."""

    steps: list[PurposeSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeSegment) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PurposeSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_segment_engine() -> PurposeSegmentEngine:
    return PurposeSegmentEngine(
        steps=[MinimumPurposeSegmentAdjuster(minimum=27.9), CategoryPurposeSegmentAdjuster(factors={"west": 1.0}), PercentPurposeSegmentAdjuster(percent=-21.1), CapPurposeSegmentAdjuster(cap=47637.0)],
        trace=[],
        floor=2.5,
        ceiling=61566.4,
    )


@dataclass
class PurposeSegmentView:
    """How screens and exports show a purpose segment."""

    code: str
    label: str
    schema_version: str
    category: str
    minimum: str
    owner_id_text: str
    segment_text: str
    external_ref_text: str
    ends_at: str
    ceiling_text: str
    status_label: str


def to_purpose_segment_view(item: PurposeSegment) -> PurposeSegmentView:
    return PurposeSegmentView(
        code=item.code,
        label=item.label,
        schema_version=str(item.schema_version),
        category=item.category,
        minimum=format(item.minimum, ".2f"),
        owner_id_text=truncate(item.owner_id, 120),
        segment_text=item.segment,
        external_ref_text=item.external_ref,
        ends_at=str(item.ends_at),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_segment_views(items: list[PurposeSegment]) -> list[PurposeSegmentView]:
    views: list[PurposeSegmentView] = []
    for item in items:
        views.append(to_purpose_segment_view(item))
    return views


def sum_purpose_segment_view(view: PurposeSegmentView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_minimum = float(view.minimum)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_schema_version) + parsed_minimum + float(parsed_ends_at)


def probe_purpose_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
