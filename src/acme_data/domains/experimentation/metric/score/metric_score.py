"""Metric scores: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class MetricScoreStatus(StrEnum):
    """Where a metric score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricScore:
    """The record of a metric score and its current status."""

    code: str
    title: str
    starts_at: int
    expires_at: int
    ends_at: int
    updated_at: int
    status: MetricScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricScoreStatus) -> bool:
        match self.status:
            case MetricScoreStatus.PLANNED:
                match next_:
                    case MetricScoreStatus.IN_PROGRESS | MetricScoreStatus.COMPLETED:
                        return True
                return False
            case MetricScoreStatus.SCHEDULED:
                match next_:
                    case MetricScoreStatus.IN_PROGRESS | MetricScoreStatus.COMPLETED:
                        return True
                return False
            case MetricScoreStatus.IN_PROGRESS:
                return next_ == MetricScoreStatus.COMPLETED
            case MetricScoreStatus.COMPLETED:
                return next_ == MetricScoreStatus.CANCELLED
        return False

    def move_to(self, next_: MetricScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.starts_at), 2)

    def copy(self) -> MetricScore:
        return MetricScore(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_score(code: str, title: str) -> MetricScore:
    """Starts a metric score in status planned."""
    return MetricScore(
        code=code,
        title=title,
        starts_at=0,
        expires_at=0,
        ends_at=0,
        updated_at=0,
        status=MetricScoreStatus.PLANNED,
    )


class MetricScoreRule(Protocol):
    """A rule a metric score must pass. Check returns its problems, or none."""

    def check(self, item: MetricScore) -> list[str]: ...


@dataclass
class MetricScoreUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MetricScore) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class MetricScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: MetricScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class MetricScoreTitleLengthRule:
    max_length: int

    def check(self, item: MetricScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricScoreStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: MetricScore) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricScoreWindowRule:
    max_span: int

    def check(self, item: MetricScore) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class MetricScoreRequiredCodeRule:
    message: str

    def check(self, item: MetricScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricScoreValidator:
    """Runs every rule of a metric score."""

    rules: list[MetricScoreRule]

    def validate(self, item: MetricScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_score_validator() -> MetricScoreValidator:
    return MetricScoreValidator(
        rules=[MetricScoreUpdatedAtRangeRule(min=3600, max=86400), MetricScoreAllowedTitleRule(allowed=[]), MetricScoreTitleLengthRule(max_length=32), MetricScoreStartsAtRangeRule(min=32, max=32), MetricScoreWindowRule(max_span=64), MetricScoreRequiredCodeRule(message="metric score needs this field")],
    )


class MetricScoreStore(Protocol):
    """Keeps metric scores by code."""

    def find(self, code: str) -> MetricScore | None: ...

    def save(self, item: MetricScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricScore]: ...


@dataclass
class MemoryMetricScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricScore]
    order: list[str]

    def find(self, code: str) -> MetricScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricScore) -> None:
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

    def list(self) -> list[MetricScore]:
        out: list[MetricScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_score_store() -> MetricScoreStore:
    return MemoryMetricScoreStore(items={}, order=[])


@dataclass
class CachedMetricScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricScoreStore
    entries: dict[str, MetricScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricScore]:
        return self.inner.list()


def new_cached_metric_score_store(inner: MemoryMetricScoreStore, ttl: int, clock: Clock) -> MetricScoreStore:
    return CachedMetricScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricScoreQuery:
    """Selects metric scores. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricScore]) -> list[MetricScore]:
        matched: list[MetricScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_scores(store: MetricScoreStore, query: MetricScoreQuery) -> list[MetricScore]:
    return query.apply(store.list())


class MetricScoreAdjuster(Protocol):
    """One step of the metric score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricScore, value: float) -> float: ...


@dataclass
class PercentMetricScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMetricScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleMetricScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MetricScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricScoreEngine:
    """Runs the metric score steps in order and keeps a trace of each."""

    steps: list[MetricScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricScore) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_score_engine() -> MetricScoreEngine:
    return MetricScoreEngine(
        steps=[PercentMetricScoreAdjuster(percent=22.0), MinimumMetricScoreAdjuster(minimum=19.8), TitleMetricScoreAdjuster(factors={"south": 0.82, "central": 0.7, "west": 1.04})],
        trace=[],
        floor=0.4,
        ceiling=43172.1,
    )


def metric_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65214.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65214.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_metric_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
