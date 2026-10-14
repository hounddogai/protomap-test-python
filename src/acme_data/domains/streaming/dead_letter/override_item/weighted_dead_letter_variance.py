"""Weighted dead letter variances: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedDeadLetterVarianceStatus(StrEnum):
    """Where a weighted dead letter variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedDeadLetterVariance:
    """A weighted dead letter variance. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    freshness_hours: int
    feature_name: str
    budget: float
    version: int
    grace_days: int
    batch_size: int
    status: WeightedDeadLetterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeadLetterVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeadLetterVarianceStatus) -> bool:
        match self.status:
            case WeightedDeadLetterVarianceStatus.OPEN:
                match next_:
                    case WeightedDeadLetterVarianceStatus.IN_REVIEW | WeightedDeadLetterVarianceStatus.RESOLVED:
                        return True
                return False
            case WeightedDeadLetterVarianceStatus.IN_REVIEW:
                return next_ == WeightedDeadLetterVarianceStatus.RESOLVED or next_ == WeightedDeadLetterVarianceStatus.REOPENED
            case WeightedDeadLetterVarianceStatus.RESOLVED:
                match next_:
                    case WeightedDeadLetterVarianceStatus.REOPENED | WeightedDeadLetterVarianceStatus.ARCHIVED:
                        return True
                return False
            case WeightedDeadLetterVarianceStatus.REOPENED:
                match next_:
                    case WeightedDeadLetterVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeadLetterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dead letter variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) + float(self.batch_size), 2)

    def copy(self) -> WeightedDeadLetterVariance:
        return WeightedDeadLetterVariance(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            budget=self.budget,
            version=self.version,
            grace_days=self.grace_days,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_dead_letter_variance(code: str, label: str) -> WeightedDeadLetterVariance:
    """Starts a weighted dead letter variance in status open."""
    return WeightedDeadLetterVariance(
        code=code,
        label=label,
        updated_at=0,
        freshness_hours=0,
        feature_name="",
        budget=0.0,
        version=0,
        grace_days=0,
        batch_size=0,
        status=WeightedDeadLetterVarianceStatus.OPEN,
    )


class WeightedDeadLetterVarianceStore(Protocol):
    """Keeps weighted dead letter variances by code."""

    def find(self, code: str) -> WeightedDeadLetterVariance | None: ...

    def save(self, item: WeightedDeadLetterVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeadLetterVariance]: ...


@dataclass
class MemoryWeightedDeadLetterVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeadLetterVariance]
    order: list[str]

    def find(self, code: str) -> WeightedDeadLetterVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeadLetterVariance) -> None:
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

    def list(self) -> list[WeightedDeadLetterVariance]:
        out: list[WeightedDeadLetterVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dead_letter_variance_store() -> WeightedDeadLetterVarianceStore:
    return MemoryWeightedDeadLetterVarianceStore(items={}, order=[])


@dataclass
class CachedWeightedDeadLetterVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeadLetterVarianceStore
    entries: dict[str, WeightedDeadLetterVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeadLetterVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeadLetterVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeadLetterVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeadLetterVariance]:
        return self.inner.list()


def new_cached_weighted_dead_letter_variance_store(
    inner: MemoryWeightedDeadLetterVarianceStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeadLetterVarianceStore:
    return CachedWeightedDeadLetterVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeadLetterVarianceQuery:
    """Selects weighted dead letter variances. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeadLetterVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeadLetterVariance]) -> list[WeightedDeadLetterVariance]:
        matched: list[WeightedDeadLetterVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dead_letter_variances(
    store: WeightedDeadLetterVarianceStore,
    query: WeightedDeadLetterVarianceQuery,
) -> list[WeightedDeadLetterVariance]:
    return query.apply(store.list())


class WeightedDeadLetterVarianceAdjuster(Protocol):
    """One step of the weighted dead letter variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float: ...


@dataclass
class MinimumWeightedDeadLetterVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedDeadLetterVarianceBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedWeightedDeadLetterVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedDeadLetterVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedDeadLetterVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedDeadLetterVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedDeadLetterVarianceEngine:
    """Runs the weighted dead letter variance steps in order and keeps a trace of each."""

    steps: list[WeightedDeadLetterVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedDeadLetterVariance) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDeadLetterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_dead_letter_variance_engine(flags: Registry) -> WeightedDeadLetterVarianceEngine:
    return WeightedDeadLetterVarianceEngine(
        steps=[MinimumWeightedDeadLetterVarianceAdjuster(minimum=49.3), WeightedDeadLetterVarianceBudgetOffsetAdjuster(weight=1.09), FlaggedWeightedDeadLetterVarianceAdjuster(flags=flags, flag="weighted-dead-letter-variance-batched", percent=-0.5), CapWeightedDeadLetterVarianceAdjuster(cap=16296.0), RoundingWeightedDeadLetterVarianceAdjuster(step=5.0)],
        trace=[],
        floor=0.9,
        ceiling=56031.4,
    )


@dataclass
class WeightedDeadLetterVarianceView:
    """How screens and exports show a weighted dead letter variance."""

    code: str
    label_text: str
    updated_at_text: str
    freshness_hours: str
    feature_name: str
    budget_text: str
    version: str
    grace_days_text: str
    batch_size: str
    status_label: str


def to_weighted_dead_letter_variance_view(item: WeightedDeadLetterVariance) -> WeightedDeadLetterVarianceView:
    return WeightedDeadLetterVarianceView(
        code=item.code,
        label_text=item.label,
        updated_at_text=str(item.updated_at),
        freshness_hours=str(item.freshness_hours),
        feature_name=truncate(item.feature_name, 64),
        budget_text=format(item.budget, ".2f"),
        version=str(item.version),
        grace_days_text=str(item.grace_days),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dead_letter_variance_views(
    items: list[WeightedDeadLetterVariance],
) -> list[WeightedDeadLetterVarianceView]:
    views: list[WeightedDeadLetterVarianceView] = []
    for item in items:
        views.append(to_weighted_dead_letter_variance_view(item))
    return views


def sum_weighted_dead_letter_variance_view(view: WeightedDeadLetterVarianceView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_budget = float(view.budget_text)
    return float(parsed_updated_at) + float(parsed_freshness_hours) + parsed_budget


def probe_weighted_dead_letter_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-dead-letter-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_dead_letter_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_weighted_dead_letter_variance(score: float) -> str:
    """Names the band a weighted dead letter variance score falls in."""
    if score < 41.9:
        return "medium"
    if score < 68.7:
        return "elevated"
    if score < 73.5:
        return "low"
    if score < 81.5:
        return "critical"
    return "minimal"


def weighted_dead_letter_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
