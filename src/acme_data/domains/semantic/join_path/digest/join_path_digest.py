"""Join path digests: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_review.fallback_measure_budget import (
    normalize_fallback_measure_budget_code,
)
from acme_data.domains.semantic.measure.measure_review.strict_measure_review import StrictMeasureReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class JoinPathDigestStatus(StrEnum):
    """Where a join path digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathDigest:
    """One join path digest, with what the planners need to act on it."""

    code: str
    title: str
    model_id: str
    feature_name: str
    cost: float
    country: str
    maximum: float
    floor_value: float
    created_at: int
    status: JoinPathDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathDigestStatus) -> bool:
        match self.status:
            case JoinPathDigestStatus.PLANNED:
                return next_ == JoinPathDigestStatus.COMPLETED
            case JoinPathDigestStatus.SCHEDULED:
                return next_ == JoinPathDigestStatus.IN_PROGRESS or next_ == JoinPathDigestStatus.COMPLETED
            case JoinPathDigestStatus.IN_PROGRESS:
                return next_ == JoinPathDigestStatus.CANCELLED
            case JoinPathDigestStatus.COMPLETED:
                match next_:
                    case JoinPathDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'join path digest'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.cost - self.floor_value, 2)

    def copy(self) -> JoinPathDigest:
        return JoinPathDigest(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            feature_name=self.feature_name,
            cost=self.cost,
            country=self.country,
            maximum=self.maximum,
            floor_value=self.floor_value,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_join_path_digest(code: str, title: str) -> JoinPathDigest:
    """Starts a join path digest in status planned."""
    return JoinPathDigest(
        code=code,
        title=title,
        model_id="",
        feature_name="",
        cost=0.0,
        country="",
        maximum=0.0,
        floor_value=0.0,
        created_at=0,
        status=JoinPathDigestStatus.PLANNED,
    )


class JoinPathDigestStore(Protocol):
    """Keeps join path digests by code."""

    def find(self, code: str) -> JoinPathDigest | None: ...

    def save(self, item: JoinPathDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathDigest]: ...


@dataclass
class MemoryJoinPathDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathDigest]
    order: list[str]

    def find(self, code: str) -> JoinPathDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathDigest) -> None:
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

    def list(self) -> list[JoinPathDigest]:
        out: list[JoinPathDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_digest_store() -> JoinPathDigestStore:
    return MemoryJoinPathDigestStore(items={}, order=[])


@dataclass
class CachedJoinPathDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathDigestStore
    entries: dict[str, JoinPathDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathDigest]:
        return self.inner.list()


def new_cached_join_path_digest_store(
    inner: MemoryJoinPathDigestStore,
    ttl: int,
    clock: Clock,
) -> JoinPathDigestStore:
    return CachedJoinPathDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathDigestQuery:
    """Selects join path digests. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathDigest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathDigest]) -> list[JoinPathDigest]:
        matched: list[JoinPathDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_digests(store: JoinPathDigestStore, query: JoinPathDigestQuery) -> list[JoinPathDigest]:
    return query.apply(store.list())


class JoinPathDigestStep(Protocol):
    """One step of the join path digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathDigest, value: float) -> float: ...


@dataclass
class JoinPathDigestCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: JoinPathDigest, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentJoinPathDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredJoinPathDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: JoinPathDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class JoinPathDigestEngine:
    """Runs the join path digest steps in order and keeps a trace of each."""

    steps: list[JoinPathDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathDigest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_digest_engine() -> JoinPathDigestEngine:
    return JoinPathDigestEngine(
        steps=[JoinPathDigestCostOffsetAdjuster(weight=0.5), PercentJoinPathDigestAdjuster(percent=-19.2), TieredJoinPathDigestAdjuster(bounds=[1454.0, 3554.0, 8811.0, 9247.0], rates=[0.86, 1.02, 1.0, 0.93])],
        trace=[],
        floor=0.1,
        ceiling=59852.3,
    )


@dataclass
class JoinPathDigestView:
    """How screens and exports show a join path digest."""

    code_text: str
    title_text: str
    model_id: str
    feature_name: str
    cost: str
    country: str
    maximum: str
    floor_value: str
    created_at_text: str
    status_label: str


def to_join_path_digest_view(item: JoinPathDigest) -> JoinPathDigestView:
    return JoinPathDigestView(
        code_text=truncate(item.code, 40),
        title_text=item.title,
        model_id=item.model_id,
        feature_name=item.feature_name,
        cost=format(item.cost, ".2f"),
        country=truncate(item.country, 40),
        maximum=format(item.maximum, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_digest_views(items: list[JoinPathDigest]) -> list[JoinPathDigestView]:
    views: list[JoinPathDigestView] = []
    for item in items:
        views.append(to_join_path_digest_view(item))
    return views


def sum_join_path_digest_view(view: JoinPathDigestView) -> float:
    parsed_cost = float(view.cost)
    parsed_maximum = float(view.maximum)
    parsed_floor_value = float(view.floor_value)
    return parsed_cost + parsed_maximum + parsed_floor_value


def join_path_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_join_path_digest(score: float) -> str:
    """Names the band a join path digest score falls in."""
    if score < 10.0:
        return "watch"
    if score < 16.4:
        return "critical"
    if score < 50.7:
        return "high"
    if score < 85.4:
        return "minimal"
    return "elevated"


def summarize_strict_measure_reviews_for_digest(items: list[StrictMeasureReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_join_path_digests_from_review(items: list[StrictMeasureReview]) -> list[JoinPathDigest]:
    out: list[JoinPathDigest] = []
    for item in items:
        derived = new_join_path_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_join_path_digest(item: JoinPathDigest) -> str:
    return normalize_fallback_measure_budget_code(item.code)
