"""Weighted replay reviews: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedReplayReviewStatus(StrEnum):
    """Where a weighted replay review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedReplayReview:
    """A weighted replay review as the replay team keeps it."""

    code: str
    title: str
    reviewer: str
    cost: float
    name: str
    status: WeightedReplayReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedReplayReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedReplayReviewStatus) -> bool:
        match self.status:
            case WeightedReplayReviewStatus.CREATED:
                match next_:
                    case WeightedReplayReviewStatus.VALIDATED:
                        return True
                return False
            case WeightedReplayReviewStatus.VALIDATED:
                match next_:
                    case WeightedReplayReviewStatus.PUBLISHED | WeightedReplayReviewStatus.RETIRED:
                        return True
                return False
            case WeightedReplayReviewStatus.PUBLISHED:
                match next_:
                    case WeightedReplayReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedReplayReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted replay review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> WeightedReplayReview:
        return WeightedReplayReview(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            cost=self.cost,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_replay_review(code: str, title: str) -> WeightedReplayReview:
    """Starts a weighted replay review in status created."""
    return WeightedReplayReview(
        code=code,
        title=title,
        reviewer="",
        cost=0.0,
        name="",
        status=WeightedReplayReviewStatus.CREATED,
    )


class WeightedReplayReviewStore(Protocol):
    """Keeps weighted replay reviews by code."""

    def find(self, code: str) -> WeightedReplayReview | None: ...

    def save(self, item: WeightedReplayReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedReplayReview]: ...


@dataclass
class MemoryWeightedReplayReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedReplayReview]
    order: list[str]

    def find(self, code: str) -> WeightedReplayReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedReplayReview) -> None:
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

    def list(self) -> list[WeightedReplayReview]:
        out: list[WeightedReplayReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_replay_review_store() -> WeightedReplayReviewStore:
    return MemoryWeightedReplayReviewStore(items={}, order=[])


@dataclass
class CachedWeightedReplayReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedReplayReviewStore
    entries: dict[str, WeightedReplayReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedReplayReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedReplayReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedReplayReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedReplayReview]:
        return self.inner.list()


def new_cached_weighted_replay_review_store(
    inner: MemoryWeightedReplayReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedReplayReviewStore:
    return CachedWeightedReplayReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedReplayReviewQuery:
    """Selects weighted replay reviews. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedReplayReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedReplayReview]) -> list[WeightedReplayReview]:
        matched: list[WeightedReplayReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_replay_reviews(
    store: WeightedReplayReviewStore,
    query: WeightedReplayReviewQuery,
) -> list[WeightedReplayReview]:
    return query.apply(store.list())


class WeightedReplayReviewModifier(Protocol):
    """One step of the weighted replay review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedReplayReview, value: float) -> float: ...


@dataclass
class RoundingWeightedReplayReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedReplayReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedReplayReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedReplayReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedReplayReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedReplayReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedReplayReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedReplayReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedReplayReviewEngine:
    """Runs the weighted replay review steps in order and keeps a trace of each."""

    steps: list[WeightedReplayReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedReplayReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedReplayReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_replay_review_engine() -> WeightedReplayReviewEngine:
    return WeightedReplayReviewEngine(
        steps=[RoundingWeightedReplayReviewAdjuster(step=0.25), TitleWeightedReplayReviewAdjuster(factors={"west": 0.71, "central": 0.81}), MinimumWeightedReplayReviewAdjuster(minimum=23.4), PercentWeightedReplayReviewAdjuster(percent=6.1)],
        trace=[],
        floor=1.5,
        ceiling=98408.4,
    )


@dataclass
class WeightedReplayReviewView:
    """How screens and exports show a weighted replay review."""

    code: str
    title: str
    reviewer_text: str
    cost: str
    name: str
    status_label: str


def to_weighted_replay_review_view(item: WeightedReplayReview) -> WeightedReplayReviewView:
    return WeightedReplayReviewView(
        code=item.code,
        title=item.title,
        reviewer_text=item.reviewer,
        cost=format(item.cost, ".2f"),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_replay_review_views(items: list[WeightedReplayReview]) -> list[WeightedReplayReviewView]:
    views: list[WeightedReplayReviewView] = []
    for item in items:
        views.append(to_weighted_replay_review_view(item))
    return views


def sum_weighted_replay_review_view(view: WeightedReplayReviewView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class WeightedReplayReviewReport:
    """Totals of weighted replay reviews by title."""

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


def build_weighted_replay_review_report(
    title: str,
    items: list[WeightedReplayReview],
    clock: Clock,
) -> WeightedReplayReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedReplayReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_replay_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_replay_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def weighted_replay_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_replay_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
