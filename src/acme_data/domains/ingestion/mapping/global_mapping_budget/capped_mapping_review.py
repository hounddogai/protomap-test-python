"""Capped mapping reviews: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedMappingReviewStatus(StrEnum):
    """Where a capped mapping review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedMappingReview:
    """A capped mapping review. Its code is unique within a tenant."""

    code: str
    title: str
    region: str
    duration_minutes: int
    capacity: int
    model_id: str
    pinned: bool
    row_count: int
    source: str
    status: CappedMappingReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedMappingReviewStatus) -> bool:
        match self.status:
            case CappedMappingReviewStatus.PLANNED:
                return next_ == CappedMappingReviewStatus.IN_PROGRESS or next_ == CappedMappingReviewStatus.COMPLETED
            case CappedMappingReviewStatus.SCHEDULED:
                return next_ == CappedMappingReviewStatus.COMPLETED or next_ == CappedMappingReviewStatus.CANCELLED
            case CappedMappingReviewStatus.IN_PROGRESS:
                match next_:
                    case CappedMappingReviewStatus.COMPLETED | CappedMappingReviewStatus.CANCELLED:
                        return True
                return False
            case CappedMappingReviewStatus.COMPLETED:
                return next_ == CappedMappingReviewStatus.CANCELLED
        return False

    def move_to(self, next_: CappedMappingReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped mapping review'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.capacity) + float(self.duration_minutes), 2)

    def copy(self) -> CappedMappingReview:
        return CappedMappingReview(
            code=self.code,
            title=self.title,
            region=self.region,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            model_id=self.model_id,
            pinned=self.pinned,
            row_count=self.row_count,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_mapping_review(code: str, title: str) -> CappedMappingReview:
    """Starts a capped mapping review in status planned."""
    return CappedMappingReview(
        code=code,
        title=title,
        region="",
        duration_minutes=0,
        capacity=0,
        model_id="",
        pinned=False,
        row_count=0,
        source="",
        status=CappedMappingReviewStatus.PLANNED,
    )


class CappedMappingReviewStore(Protocol):
    """Keeps capped mapping reviews by code."""

    def find(self, code: str) -> CappedMappingReview | None: ...

    def save(self, item: CappedMappingReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMappingReview]: ...


@dataclass
class MemoryCappedMappingReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMappingReview]
    order: list[str]

    def find(self, code: str) -> CappedMappingReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMappingReview) -> None:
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

    def list(self) -> list[CappedMappingReview]:
        out: list[CappedMappingReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_mapping_review_store() -> CappedMappingReviewStore:
    return MemoryCappedMappingReviewStore(items={}, order=[])


@dataclass
class CachedCappedMappingReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMappingReviewStore
    entries: dict[str, CappedMappingReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMappingReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMappingReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMappingReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMappingReview]:
        return self.inner.list()


def new_cached_capped_mapping_review_store(
    inner: MemoryCappedMappingReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedMappingReviewStore:
    return CachedCappedMappingReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedMappingReviewQuery:
    """Selects capped mapping reviews. Empty fields match all."""

    region: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMappingReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMappingReview]) -> list[CappedMappingReview]:
        matched: list[CappedMappingReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_mapping_reviews(
    store: CappedMappingReviewStore,
    query: CappedMappingReviewQuery,
) -> list[CappedMappingReview]:
    return query.apply(store.list())


class CappedMappingReviewFactor(Protocol):
    """One step of the capped mapping review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMappingReview, value: float) -> float: ...


@dataclass
class PercentCappedMappingReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionCappedMappingReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedMappingReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedMappingReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedMappingReviewCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingCappedMappingReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedMappingReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedMappingReviewEngine:
    """Runs the capped mapping review steps in order and keeps a trace of each."""

    steps: list[CappedMappingReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedMappingReview) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedMappingReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_mapping_review_engine() -> CappedMappingReviewEngine:
    return CappedMappingReviewEngine(
        steps=[PercentCappedMappingReviewAdjuster(percent=-1.0), RegionCappedMappingReviewAdjuster(factors={"retail": 1.05}), MinimumCappedMappingReviewAdjuster(minimum=13.4), CapCappedMappingReviewAdjuster(cap=7446.0), CappedMappingReviewCapacityOffsetAdjuster(weight=0.31), RoundingCappedMappingReviewAdjuster(step=0.5)],
        trace=[],
        floor=1.8,
        ceiling=13093.0,
    )


def capped_mapping_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_capped_mapping_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-mapping-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_capped_mapping_review_code(code: str) -> str:
    """Puts a capped mapping review code in its canonical CMR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CMR-"):
        return clean
    return f"CMR-{clean.replace(' ', '-')}"
