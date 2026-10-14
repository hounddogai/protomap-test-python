"""Regional replay reviews: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_quota.topic_rule import TopicRule
from acme_data.domains.streaming.topic.topic_quota.weighted_topic_template import weighted_topic_template_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class RegionalReplayReviewStatus(StrEnum):
    """Where a regional replay review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalReplayReview:
    """A regional replay review. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    label: str
    ceiling: float
    status: RegionalReplayReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayReviewStatus) -> bool:
        match self.status:
            case RegionalReplayReviewStatus.PLANNED:
                return next_ == RegionalReplayReviewStatus.IN_PROGRESS or next_ == RegionalReplayReviewStatus.COMPLETED
            case RegionalReplayReviewStatus.SCHEDULED:
                match next_:
                    case RegionalReplayReviewStatus.IN_PROGRESS | RegionalReplayReviewStatus.CANCELLED:
                        return True
                return False
            case RegionalReplayReviewStatus.IN_PROGRESS:
                return next_ == RegionalReplayReviewStatus.COMPLETED
            case RegionalReplayReviewStatus.COMPLETED:
                return next_ == RegionalReplayReviewStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalReplayReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional replay review'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.ceiling - float(self.window_days), 2)

    def copy(self) -> RegionalReplayReview:
        return RegionalReplayReview(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            label=self.label,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_replay_review(code: str, title: str) -> RegionalReplayReview:
    """Starts a regional replay review in status planned."""
    return RegionalReplayReview(
        code=code,
        title=title,
        window_days=0,
        label="",
        ceiling=0.0,
        status=RegionalReplayReviewStatus.PLANNED,
    )


class RegionalReplayReviewStore(Protocol):
    """Keeps regional replay reviews by code."""

    def find(self, code: str) -> RegionalReplayReview | None: ...

    def save(self, item: RegionalReplayReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplayReview]: ...


@dataclass
class MemoryRegionalReplayReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplayReview]
    order: list[str]

    def find(self, code: str) -> RegionalReplayReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplayReview) -> None:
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

    def list(self) -> list[RegionalReplayReview]:
        out: list[RegionalReplayReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_review_store() -> RegionalReplayReviewStore:
    return MemoryRegionalReplayReviewStore(items={}, order=[])


@dataclass
class CachedRegionalReplayReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayReviewStore
    entries: dict[str, RegionalReplayReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplayReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplayReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplayReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplayReview]:
        return self.inner.list()


def new_cached_regional_replay_review_store(
    inner: MemoryRegionalReplayReviewStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayReviewStore:
    return CachedRegionalReplayReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayReviewQuery:
    """Selects regional replay reviews. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplayReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplayReview]) -> list[RegionalReplayReview]:
        matched: list[RegionalReplayReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_reviews(
    store: RegionalReplayReviewStore,
    query: RegionalReplayReviewQuery,
) -> list[RegionalReplayReview]:
    return query.apply(store.list())


class RegionalReplayReviewModifier(Protocol):
    """One step of the regional replay review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplayReview, value: float) -> float: ...


@dataclass
class PercentRegionalReplayReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalReplayReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalReplayReviewWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RegionalReplayReview, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class MinimumRegionalReplayReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplayReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalReplayReviewEngine:
    """Runs the regional replay review steps in order and keeps a trace of each."""

    steps: list[RegionalReplayReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalReplayReview) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalReplayReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_replay_review_engine() -> RegionalReplayReviewEngine:
    return RegionalReplayReviewEngine(
        steps=[PercentRegionalReplayReviewAdjuster(percent=-3.5), RegionalReplayReviewWindowDaysOffsetAdjuster(weight=1.62), MinimumRegionalReplayReviewAdjuster(minimum=40.4)],
        trace=[],
        floor=3.9,
        ceiling=26998.2,
    )


@dataclass
class RegionalReplayReviewView:
    """How screens and exports show a regional replay review."""

    code: str
    title: str
    window_days: str
    label: str
    ceiling: str
    status_label: str


def to_regional_replay_review_view(item: RegionalReplayReview) -> RegionalReplayReviewView:
    return RegionalReplayReviewView(
        code=item.code,
        title=item.title,
        window_days=str(item.window_days),
        label=truncate(item.label, 40),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_review_views(items: list[RegionalReplayReview]) -> list[RegionalReplayReviewView]:
    views: list[RegionalReplayReviewView] = []
    for item in items:
        views.append(to_regional_replay_review_view(item))
    return views


def sum_regional_replay_review_view(view: RegionalReplayReviewView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_window_days) + parsed_ceiling


def regional_replay_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def regional_replay_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_topic_rules_for_review(items: list[TopicRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_replay_reviews_from_rule(items: list[TopicRule]) -> list[RegionalReplayReview]:
    out: list[RegionalReplayReview] = []
    for item in items:
        derived = new_regional_replay_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_regional_replay_review(item: RegionalReplayReview) -> float:
    return weighted_topic_template_weight(9, True)
