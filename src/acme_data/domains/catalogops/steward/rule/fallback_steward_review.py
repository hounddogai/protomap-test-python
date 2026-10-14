"""Fallback steward reviews: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackStewardReviewStatus(StrEnum):
    """Where a fallback steward review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackStewardReview:
    """The record of a fallback steward review and its current status."""

    code: str
    label: str
    visible: bool
    capacity: int
    budget: float
    status: FallbackStewardReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardReviewStatus) -> bool:
        match self.status:
            case FallbackStewardReviewStatus.REQUESTED:
                match next_:
                    case FallbackStewardReviewStatus.GRANTED:
                        return True
                return False
            case FallbackStewardReviewStatus.GRANTED:
                match next_:
                    case FallbackStewardReviewStatus.REVOKED | FallbackStewardReviewStatus.EXPIRED:
                        return True
                return False
            case FallbackStewardReviewStatus.REVOKED:
                return next_ == FallbackStewardReviewStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackStewardReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback steward review'} {self.code}"

    def projected_load(self) -> float:
        return round(self.budget - float(self.capacity), 2)

    def copy(self) -> FallbackStewardReview:
        return FallbackStewardReview(
            code=self.code,
            label=self.label,
            visible=self.visible,
            capacity=self.capacity,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_steward_review(code: str, label: str) -> FallbackStewardReview:
    """Starts a fallback steward review in status requested."""
    return FallbackStewardReview(
        code=code,
        label=label,
        visible=False,
        capacity=0,
        budget=0.0,
        status=FallbackStewardReviewStatus.REQUESTED,
    )


class FallbackStewardReviewStore(Protocol):
    """Keeps fallback steward reviews by code."""

    def find(self, code: str) -> FallbackStewardReview | None: ...

    def save(self, item: FallbackStewardReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardReview]: ...


@dataclass
class MemoryFallbackStewardReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardReview]
    order: list[str]

    def find(self, code: str) -> FallbackStewardReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardReview) -> None:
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

    def list(self) -> list[FallbackStewardReview]:
        out: list[FallbackStewardReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_review_store() -> FallbackStewardReviewStore:
    return MemoryFallbackStewardReviewStore(items={}, order=[])


@dataclass
class CachedFallbackStewardReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardReviewStore
    entries: dict[str, FallbackStewardReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardReview]:
        return self.inner.list()


def new_cached_fallback_steward_review_store(
    inner: MemoryFallbackStewardReviewStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardReviewStore:
    return CachedFallbackStewardReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardReviewQuery:
    """Selects fallback steward reviews. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardReview]) -> list[FallbackStewardReview]:
        matched: list[FallbackStewardReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_reviews(
    store: FallbackStewardReviewStore,
    query: FallbackStewardReviewQuery,
) -> list[FallbackStewardReview]:
    return query.apply(store.list())


class FallbackStewardReviewStep(Protocol):
    """One step of the fallback steward review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStewardReview, value: float) -> float: ...


@dataclass
class PercentFallbackStewardReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackStewardReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackStewardReviewBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedFallbackStewardReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackStewardReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackStewardReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStewardReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackStewardReviewEngine:
    """Runs the fallback steward review steps in order and keeps a trace of each."""

    steps: list[FallbackStewardReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStewardReview) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[FallbackStewardReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_steward_review_engine(flags: Registry) -> FallbackStewardReviewEngine:
    return FallbackStewardReviewEngine(
        steps=[PercentFallbackStewardReviewAdjuster(percent=7.6), CapFallbackStewardReviewAdjuster(cap=47907.0), FallbackStewardReviewBudgetOffsetAdjuster(weight=1.25), FlaggedFallbackStewardReviewAdjuster(flags=flags, flag="fallback-steward-review-fallback", percent=9.7), RoundingFallbackStewardReviewAdjuster(step=0.25), TieredFallbackStewardReviewAdjuster(bounds=[5441.0, 5727.0, 7109.0, 9190.0], rates=[1.08, 1.16, 1.2, 0.99])],
        trace=[],
        floor=2.9,
        ceiling=27847.0,
    )


@dataclass
class FallbackStewardReviewView:
    """How screens and exports show a fallback steward review."""

    code_text: str
    label: str
    visible: str
    capacity_text: str
    budget_text: str
    status_label: str


def to_fallback_steward_review_view(item: FallbackStewardReview) -> FallbackStewardReviewView:
    return FallbackStewardReviewView(
        code_text=item.code,
        label=item.label,
        visible=f"{item.visible}",
        capacity_text=str(item.capacity),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_review_views(items: list[FallbackStewardReview]) -> list[FallbackStewardReviewView]:
    views: list[FallbackStewardReviewView] = []
    for item in items:
        views.append(to_fallback_steward_review_view(item))
    return views


def sum_fallback_steward_review_view(view: FallbackStewardReviewView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_capacity) + parsed_budget


def classify_fallback_steward_review(score: float) -> str:
    """Names the band a fallback steward review score falls in."""
    if score < 5.3:
        return "high"
    if score < 77.1:
        return "medium"
    return "minimal"


def merge_fallback_steward_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
