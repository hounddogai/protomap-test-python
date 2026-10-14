"""Scheduled query plan scores: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class ScheduledQueryPlanScoreStatus(StrEnum):
    """Where a scheduled query plan score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledQueryPlanScore:
    """The record of a scheduled query plan score and its current status."""

    code: str
    label: str
    job_id: str
    null_ratio: float
    expires_at: int
    status: ScheduledQueryPlanScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanScoreStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanScoreStatus.PROPOSED:
                return next_ == ScheduledQueryPlanScoreStatus.WITHDRAWN
            case ScheduledQueryPlanScoreStatus.APPROVED:
                return next_ == ScheduledQueryPlanScoreStatus.WITHDRAWN
            case ScheduledQueryPlanScoreStatus.REJECTED:
                match next_:
                    case ScheduledQueryPlanScoreStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQueryPlanScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.expires_at) - self.null_ratio, 2)

    def copy(self) -> ScheduledQueryPlanScore:
        return ScheduledQueryPlanScore(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_query_plan_score(code: str, label: str) -> ScheduledQueryPlanScore:
    """Starts a scheduled query plan score in status proposed."""
    return ScheduledQueryPlanScore(
        code=code,
        label=label,
        job_id="",
        null_ratio=0.0,
        expires_at=0,
        status=ScheduledQueryPlanScoreStatus.PROPOSED,
    )


class ScheduledQueryPlanScoreStore(Protocol):
    """Keeps scheduled query plan scores by code."""

    def find(self, code: str) -> ScheduledQueryPlanScore | None: ...

    def save(self, item: ScheduledQueryPlanScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanScore]: ...


@dataclass
class MemoryScheduledQueryPlanScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanScore]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanScore) -> None:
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

    def list(self) -> list[ScheduledQueryPlanScore]:
        out: list[ScheduledQueryPlanScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_score_store() -> ScheduledQueryPlanScoreStore:
    return MemoryScheduledQueryPlanScoreStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanScoreStore
    entries: dict[str, ScheduledQueryPlanScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanScore]:
        return self.inner.list()


def new_cached_scheduled_query_plan_score_store(
    inner: MemoryScheduledQueryPlanScoreStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanScoreStore:
    return CachedScheduledQueryPlanScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanScoreQuery:
    """Selects scheduled query plan scores. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanScore]) -> list[ScheduledQueryPlanScore]:
        matched: list[ScheduledQueryPlanScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_scores(
    store: ScheduledQueryPlanScoreStore,
    query: ScheduledQueryPlanScoreQuery,
) -> list[ScheduledQueryPlanScore]:
    return query.apply(store.list())


class ScheduledQueryPlanScoreAdjuster(Protocol):
    """One step of the scheduled query plan score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryPlanScore, value: float) -> float: ...


@dataclass
class FlaggedScheduledQueryPlanScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQueryPlanScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledQueryPlanScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledQueryPlanScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledQueryPlanScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledQueryPlanScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledQueryPlanScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledQueryPlanScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledQueryPlanScoreEngine:
    """Runs the scheduled query plan score steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryPlanScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledQueryPlanScore) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ScheduledQueryPlanScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_query_plan_score_engine(flags: Registry) -> ScheduledQueryPlanScoreEngine:
    return ScheduledQueryPlanScoreEngine(
        steps=[FlaggedScheduledQueryPlanScoreAdjuster(flags=flags, flag="scheduled-query-plan-score-lenient", percent=0.6), TieredScheduledQueryPlanScoreAdjuster(bounds=[3411.0, 4789.0, 6881.0], rates=[1.15, 1.12, 1.02]), MinimumScheduledQueryPlanScoreAdjuster(minimum=17.4), PercentScheduledQueryPlanScoreAdjuster(percent=14.7)],
        trace=[],
        floor=0.8,
        ceiling=17125.0,
    )


@dataclass
class ScheduledQueryPlanScoreView:
    """How screens and exports show a scheduled query plan score."""

    code: str
    label_text: str
    job_id: str
    null_ratio: str
    expires_at: str
    status_label: str


def to_scheduled_query_plan_score_view(item: ScheduledQueryPlanScore) -> ScheduledQueryPlanScoreView:
    return ScheduledQueryPlanScoreView(
        code=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        job_id=truncate(item.job_id, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_plan_score_views(items: list[ScheduledQueryPlanScore]) -> list[ScheduledQueryPlanScoreView]:
    views: list[ScheduledQueryPlanScoreView] = []
    for item in items:
        views.append(to_scheduled_query_plan_score_view(item))
    return views


def sum_scheduled_query_plan_score_view(view: ScheduledQueryPlanScoreView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_expires_at = int(view.expires_at)
    return parsed_null_ratio + float(parsed_expires_at)


def merge_scheduled_query_plan_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_query_plan_score(score: float) -> str:
    """Names the band a scheduled query plan score score falls in."""
    if score < 3.4:
        return "medium"
    if score < 31.5:
        return "elevated"
    if score < 52.8:
        return "minimal"
    if score < 96.9:
        return "high"
    return "ok"
