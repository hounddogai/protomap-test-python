"""Weighted topic reviews: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.metric.replay_manifest import ReplayManifest
from acme_data.domains.streaming.replay.metric.replay_metric import replay_metric_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedTopicReviewStatus(StrEnum):
    """Where a weighted topic review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedTopicReview:
    """One weighted topic review, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    ends_at: int
    currency: str
    model_id: str
    priority: int
    attempts: int
    reviewer: str
    feature_name: str
    approved: bool
    status: WeightedTopicReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicReviewStatus) -> bool:
        match self.status:
            case WeightedTopicReviewStatus.REQUESTED:
                match next_:
                    case WeightedTopicReviewStatus.REVOKED:
                        return True
                return False
            case WeightedTopicReviewStatus.GRANTED:
                return next_ == WeightedTopicReviewStatus.EXPIRED
            case WeightedTopicReviewStatus.REVOKED:
                match next_:
                    case WeightedTopicReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTopicReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.priority) + float(self.attempts), 2)

    def copy(self) -> WeightedTopicReview:
        return WeightedTopicReview(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            ends_at=self.ends_at,
            currency=self.currency,
            model_id=self.model_id,
            priority=self.priority,
            attempts=self.attempts,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_topic_review(code: str, name: str) -> WeightedTopicReview:
    """Starts a weighted topic review in status requested."""
    return WeightedTopicReview(
        code=code,
        name=name,
        attributes={},
        ends_at=0,
        currency="",
        model_id="",
        priority=0,
        attempts=0,
        reviewer="",
        feature_name="",
        approved=False,
        status=WeightedTopicReviewStatus.REQUESTED,
    )


class WeightedTopicReviewStore(Protocol):
    """Keeps weighted topic reviews by code."""

    def find(self, code: str) -> WeightedTopicReview | None: ...

    def save(self, item: WeightedTopicReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicReview]: ...


@dataclass
class MemoryWeightedTopicReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicReview]
    order: list[str]

    def find(self, code: str) -> WeightedTopicReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicReview) -> None:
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

    def list(self) -> list[WeightedTopicReview]:
        out: list[WeightedTopicReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_review_store() -> WeightedTopicReviewStore:
    return MemoryWeightedTopicReviewStore(items={}, order=[])


@dataclass
class CachedWeightedTopicReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicReviewStore
    entries: dict[str, WeightedTopicReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicReview]:
        return self.inner.list()


def new_cached_weighted_topic_review_store(
    inner: MemoryWeightedTopicReviewStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicReviewStore:
    return CachedWeightedTopicReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicReviewQuery:
    """Selects weighted topic reviews. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicReview]) -> list[WeightedTopicReview]:
        matched: list[WeightedTopicReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_reviews(
    store: WeightedTopicReviewStore,
    query: WeightedTopicReviewQuery,
) -> list[WeightedTopicReview]:
    return query.apply(store.list())


class WeightedTopicReviewAdjuster(Protocol):
    """One step of the weighted topic review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTopicReview, value: float) -> float: ...


@dataclass
class RoundingWeightedTopicReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTopicReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedTopicReviewEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: WeightedTopicReview, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapWeightedTopicReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedTopicReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedTopicReviewEngine:
    """Runs the weighted topic review steps in order and keeps a trace of each."""

    steps: list[WeightedTopicReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedTopicReview) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedTopicReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_topic_review_engine() -> WeightedTopicReviewEngine:
    return WeightedTopicReviewEngine(
        steps=[RoundingWeightedTopicReviewAdjuster(step=0.05), WeightedTopicReviewEndsAtOffsetAdjuster(weight=0.95), CapWeightedTopicReviewAdjuster(cap=12730.0)],
        trace=[],
        floor=3.0,
        ceiling=42647.8,
    )


@dataclass
class WeightedTopicReviewReport:
    """Totals of weighted topic reviews by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_topic_review_report(
    title: str,
    items: list[WeightedTopicReview],
    clock: Clock,
) -> WeightedTopicReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedTopicReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_topic_review(score: float) -> str:
    """Names the band a weighted topic review score falls in."""
    if score < 46.0:
        return "critical"
    if score < 51.5:
        return "medium"
    if score < 56.0:
        return "high"
    return "elevated"


def normalize_weighted_topic_review_code(code: str) -> str:
    """Puts a weighted topic review code in its canonical WTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WTR-"):
        return clean
    return f"WTR-{clean.replace(' ', '-')}"


def summarize_replay_manifests_for_review(items: list[ReplayManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_topic_reviews_from_manifest(items: list[ReplayManifest]) -> list[WeightedTopicReview]:
    out: list[WeightedTopicReview] = []
    for item in items:
        derived = new_weighted_topic_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_weighted_topic_review(item: WeightedTopicReview) -> str:
    return replay_metric_bucket(item.adjusted_load())
