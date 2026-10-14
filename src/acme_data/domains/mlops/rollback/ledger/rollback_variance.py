"""Rollback variances: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RollbackVarianceStatus(StrEnum):
    """Where a rollback variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollbackVariance:
    """A rollback variance. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    freshness_hours: int
    null_ratio: float
    dataset_id: str
    country: str
    expires_at: int
    status: RollbackVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackVarianceStatus) -> bool:
        match self.status:
            case RollbackVarianceStatus.CREATED:
                return next_ == RollbackVarianceStatus.VALIDATED
            case RollbackVarianceStatus.VALIDATED:
                return next_ == RollbackVarianceStatus.PUBLISHED or next_ == RollbackVarianceStatus.RETIRED
            case RollbackVarianceStatus.PUBLISHED:
                return next_ == RollbackVarianceStatus.RETIRED
        return False

    def move_to(self, next_: RollbackVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'rollback variance'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.expires_at), 2)

    def copy(self) -> RollbackVariance:
        return RollbackVariance(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            dataset_id=self.dataset_id,
            country=self.country,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rollback_variance(code: str, title: str) -> RollbackVariance:
    """Starts a rollback variance in status created."""
    return RollbackVariance(
        code=code,
        title=title,
        updated_at=0,
        freshness_hours=0,
        null_ratio=0.0,
        dataset_id="",
        country="",
        expires_at=0,
        status=RollbackVarianceStatus.CREATED,
    )


class RollbackVarianceRule(Protocol):
    """A rule a rollback variance must pass. Check returns its problems, or none."""

    def check(self, item: RollbackVariance) -> list[str]: ...


@dataclass
class RollbackVarianceAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: RollbackVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is above maximum"]
        return []


@dataclass
class RollbackVarianceExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RollbackVariance) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackVarianceRequiredTitleRule:
    message: str

    def check(self, item: RollbackVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackVarianceDatasetIdLengthRule:
    max_length: int

    def check(self, item: RollbackVariance) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackVarianceValidator:
    """Runs every rule of a rollback variance."""

    rules: list[RollbackVarianceRule]

    def validate(self, item: RollbackVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_variance_validator() -> RollbackVarianceValidator:
    return RollbackVarianceValidator(
        rules=[RollbackVarianceAllowedDatasetIdRule(allowed=["tiered", "default", "fallback"]), RollbackVarianceExpiresAtRangeRule(min=32, max=86400), RollbackVarianceRequiredTitleRule(message="rollback variance needs an entry"), RollbackVarianceDatasetIdLengthRule(max_length=80)],
    )


class RollbackVarianceStore(Protocol):
    """Keeps rollback variances by code."""

    def find(self, code: str) -> RollbackVariance | None: ...

    def save(self, item: RollbackVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackVariance]: ...


@dataclass
class MemoryRollbackVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackVariance]
    order: list[str]

    def find(self, code: str) -> RollbackVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackVariance) -> None:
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

    def list(self) -> list[RollbackVariance]:
        out: list[RollbackVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_variance_store() -> RollbackVarianceStore:
    return MemoryRollbackVarianceStore(items={}, order=[])


@dataclass
class CachedRollbackVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackVarianceStore
    entries: dict[str, RollbackVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackVariance]:
        return self.inner.list()


def new_cached_rollback_variance_store(
    inner: MemoryRollbackVarianceStore,
    ttl: int,
    clock: Clock,
) -> RollbackVarianceStore:
    return CachedRollbackVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackVarianceQuery:
    """Selects rollback variances. Empty fields match all."""

    country: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackVariance]) -> list[RollbackVariance]:
        matched: list[RollbackVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_variances(store: RollbackVarianceStore, query: RollbackVarianceQuery) -> list[RollbackVariance]:
    return query.apply(store.list())


class RollbackVarianceStep(Protocol):
    """One step of the rollback variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackVariance, value: float) -> float: ...


@dataclass
class RollbackVarianceNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: RollbackVariance, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredRollbackVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollbackVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryRollbackVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollbackVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollbackVarianceEngine:
    """Runs the rollback variance steps in order and keeps a trace of each."""

    steps: list[RollbackVarianceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackVariance) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_variance_engine(flags: Registry) -> RollbackVarianceEngine:
    return RollbackVarianceEngine(
        steps=[RollbackVarianceNullRatioOffsetAdjuster(weight=1.51), TieredRollbackVarianceAdjuster(bounds=[8469.0, 9253.0], rates=[0.97, 0.97]), FlaggedRollbackVarianceAdjuster(flags=flags, flag="rollback-variance-weighted", percent=5.5), CountryRollbackVarianceAdjuster(factors={"east": 1.01, "online": 0.9, "north": 1.24})],
        trace=[],
        floor=2.6,
        ceiling=19439.1,
    )


@dataclass
class RollbackVarianceView:
    """How screens and exports show a rollback variance."""

    code: str
    title: str
    updated_at: str
    freshness_hours: str
    null_ratio_text: str
    dataset_id: str
    country: str
    expires_at: str
    status_label: str


def to_rollback_variance_view(item: RollbackVariance) -> RollbackVarianceView:
    return RollbackVarianceView(
        code=truncate(item.code, 120),
        title=item.title,
        updated_at=str(item.updated_at),
        freshness_hours=str(item.freshness_hours),
        null_ratio_text=format(item.null_ratio, ".2f"),
        dataset_id=item.dataset_id,
        country=item.country,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_variance_views(items: list[RollbackVariance]) -> list[RollbackVarianceView]:
    views: list[RollbackVarianceView] = []
    for item in items:
        views.append(to_rollback_variance_view(item))
    return views


def sum_rollback_variance_view(view: RollbackVarianceView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_updated_at) + float(parsed_freshness_hours) + parsed_null_ratio


def rollback_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85035.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85035.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rollback_variance(score: float) -> str:
    """Names the band a rollback variance score falls in."""
    if score < 15.7:
        return "elevated"
    if score < 35.2:
        return "minimal"
    if score < 48.9:
        return "critical"
    if score < 89.6:
        return "low"
    return "high"


def rollback_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_rollback_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
