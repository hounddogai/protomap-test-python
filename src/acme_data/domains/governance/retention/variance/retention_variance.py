"""Retention variances: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RetentionVarianceStatus(StrEnum):
    """Where a retention variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionVariance:
    """One retention variance, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    discount: float
    label: str
    score: float
    ends_at: int
    title: str
    margin: float
    archived: bool
    priority: int
    status: RetentionVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionVarianceStatus) -> bool:
        match self.status:
            case RetentionVarianceStatus.PROPOSED:
                match next_:
                    case RetentionVarianceStatus.REJECTED:
                        return True
                return False
            case RetentionVarianceStatus.APPROVED:
                return next_ == RetentionVarianceStatus.REJECTED or next_ == RetentionVarianceStatus.WITHDRAWN
            case RetentionVarianceStatus.REJECTED:
                match next_:
                    case RetentionVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.retries) * self.score, 2)

    def copy(self) -> RetentionVariance:
        return RetentionVariance(
            code=self.code,
            name=self.name,
            retries=self.retries,
            discount=self.discount,
            label=self.label,
            score=self.score,
            ends_at=self.ends_at,
            title=self.title,
            margin=self.margin,
            archived=self.archived,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_variance(code: str, name: str) -> RetentionVariance:
    """Starts a retention variance in status proposed."""
    return RetentionVariance(
        code=code,
        name=name,
        retries=0,
        discount=0.0,
        label="",
        score=0.0,
        ends_at=0,
        title="",
        margin=0.0,
        archived=False,
        priority=0,
        status=RetentionVarianceStatus.PROPOSED,
    )


class RetentionVarianceRule(Protocol):
    """A rule a retention variance must pass. Check returns its problems, or none."""

    def check(self, item: RetentionVariance) -> list[str]: ...


@dataclass
class RetentionVarianceCodeLengthRule:
    max_length: int

    def check(self, item: RetentionVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionVarianceNameLengthRule:
    max_length: int

    def check(self, item: RetentionVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionVarianceScoreRangeRule:
    min: float
    max: float

    def check(self, item: RetentionVariance) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RetentionVarianceLabelLengthRule:
    max_length: int

    def check(self, item: RetentionVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionVarianceValidator:
    """Runs every rule of a retention variance."""

    rules: list[RetentionVarianceRule]

    def validate(self, item: RetentionVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_variance_validator() -> RetentionVarianceValidator:
    return RetentionVarianceValidator(
        rules=[RetentionVarianceCodeLengthRule(max_length=120), RetentionVarianceNameLengthRule(max_length=3600), RetentionVarianceScoreRangeRule(min=6.4, max=3610.8), RetentionVarianceLabelLengthRule(max_length=32)],
    )


class RetentionVarianceStore(Protocol):
    """Keeps retention variances by code."""

    def find(self, code: str) -> RetentionVariance | None: ...

    def save(self, item: RetentionVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionVariance]: ...


@dataclass
class MemoryRetentionVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionVariance]
    order: list[str]

    def find(self, code: str) -> RetentionVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionVariance) -> None:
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

    def list(self) -> list[RetentionVariance]:
        out: list[RetentionVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_variance_store() -> RetentionVarianceStore:
    return MemoryRetentionVarianceStore(items={}, order=[])


@dataclass
class CachedRetentionVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionVarianceStore
    entries: dict[str, RetentionVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionVariance]:
        return self.inner.list()


def new_cached_retention_variance_store(
    inner: MemoryRetentionVarianceStore,
    ttl: int,
    clock: Clock,
) -> RetentionVarianceStore:
    return CachedRetentionVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionVarianceQuery:
    """Selects retention variances. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionVariance]) -> list[RetentionVariance]:
        matched: list[RetentionVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_variances(
    store: RetentionVarianceStore,
    query: RetentionVarianceQuery,
) -> list[RetentionVariance]:
    return query.apply(store.list())


class RetentionVarianceFactor(Protocol):
    """One step of the retention variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionVariance, value: float) -> float: ...


@dataclass
class PercentRetentionVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRetentionVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRetentionVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRetentionVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionVarianceEngine:
    """Runs the retention variance steps in order and keeps a trace of each."""

    steps: list[RetentionVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionVariance) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RetentionVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_variance_engine(flags: Registry) -> RetentionVarianceEngine:
    return RetentionVarianceEngine(
        steps=[PercentRetentionVarianceAdjuster(percent=-22.1), TieredRetentionVarianceAdjuster(bounds=[1975.0, 3993.0, 6056.0], rates=[1.05, 0.86, 1.19]), CapRetentionVarianceAdjuster(cap=19753.0), FlaggedRetentionVarianceAdjuster(flags=flags, flag="retention-variance-default", percent=2.5)],
        trace=[],
        floor=2.0,
        ceiling=35259.9,
    )


@dataclass
class RetentionVarianceView:
    """How screens and exports show a retention variance."""

    code: str
    name: str
    retries: str
    discount_text: str
    label: str
    score: str
    ends_at_text: str
    title: str
    margin_text: str
    archived: str
    priority: str
    status_label: str


def to_retention_variance_view(item: RetentionVariance) -> RetentionVarianceView:
    return RetentionVarianceView(
        code=truncate(item.code, 120),
        name=item.name,
        retries=str(item.retries),
        discount_text=format(item.discount, ".2f"),
        label=item.label,
        score=format(item.score, ".2f"),
        ends_at_text=str(item.ends_at),
        title=truncate(item.title, 120),
        margin_text=format(item.margin, ".2f"),
        archived=f"{item.archived}",
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_retention_variance_views(items: list[RetentionVariance]) -> list[RetentionVarianceView]:
    views: list[RetentionVarianceView] = []
    for item in items:
        views.append(to_retention_variance_view(item))
    return views


def sum_retention_variance_view(view: RetentionVarianceView) -> float:
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount_text)
    parsed_score = float(view.score)
    return float(parsed_retries) + parsed_discount + parsed_score


def classify_retention_variance(score: float) -> str:
    """Names the band a retention variance score falls in."""
    if score < 25.7:
        return "critical"
    if score < 29.6:
        return "medium"
    return "watch"


def retention_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
