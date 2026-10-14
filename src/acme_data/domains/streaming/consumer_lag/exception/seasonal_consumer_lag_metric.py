"""Seasonal consumer lag metrics: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.group.schema_preference import SchemaPreference
from acme_data.domains.streaming.schema.group.tiered_schema_rule import tiered_schema_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalConsumerLagMetricStatus(StrEnum):
    """Where a seasonal consumer lag metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalConsumerLagMetric:
    """A seasonal consumer lag metric. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    accuracy: float
    category: str
    status: SeasonalConsumerLagMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagMetricStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagMetricStatus.NEW:
                match next_:
                    case SeasonalConsumerLagMetricStatus.RUNNING | SeasonalConsumerLagMetricStatus.DONE:
                        return True
                return False
            case SeasonalConsumerLagMetricStatus.QUEUED:
                return next_ == SeasonalConsumerLagMetricStatus.RUNNING or next_ == SeasonalConsumerLagMetricStatus.DONE
            case SeasonalConsumerLagMetricStatus.RUNNING:
                match next_:
                    case SeasonalConsumerLagMetricStatus.DONE | SeasonalConsumerLagMetricStatus.FAILED:
                        return True
                return False
            case SeasonalConsumerLagMetricStatus.DONE:
                return next_ == SeasonalConsumerLagMetricStatus.FAILED
        return False

    def move_to(self, next_: SeasonalConsumerLagMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal consumer lag metric'} {self.code}"

    def projected_value(self) -> float:
        return round(self.weight - self.accuracy, 2)

    def copy(self) -> SeasonalConsumerLagMetric:
        return SeasonalConsumerLagMetric(
            code=self.code,
            name=self.name,
            weight=self.weight,
            accuracy=self.accuracy,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_consumer_lag_metric(code: str, name: str) -> SeasonalConsumerLagMetric:
    """Starts a seasonal consumer lag metric in status new."""
    return SeasonalConsumerLagMetric(
        code=code,
        name=name,
        weight=0.0,
        accuracy=0.0,
        category="",
        status=SeasonalConsumerLagMetricStatus.NEW,
    )


class SeasonalConsumerLagMetricRule(Protocol):
    """A rule a seasonal consumer lag metric must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]: ...


@dataclass
class SeasonalConsumerLagMetricCategoryLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagMetricRequiredNameRule:
    message: str

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SeasonalConsumerLagMetricRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagMetricAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConsumerLagMetricRequiredCategoryRule:
    message: str

    def check(self, item: SeasonalConsumerLagMetric) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagMetricValidator:
    """Runs every rule of a seasonal consumer lag metric."""

    rules: list[SeasonalConsumerLagMetricRule]

    def validate(self, item: SeasonalConsumerLagMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConsumerLagMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsumerLagMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consumer_lag_metric_validator() -> SeasonalConsumerLagMetricValidator:
    return SeasonalConsumerLagMetricValidator(
        rules=[SeasonalConsumerLagMetricCategoryLengthRule(max_length=3600), SeasonalConsumerLagMetricRequiredNameRule(message="seasonal consumer lag metric needs this field"), SeasonalConsumerLagMetricAllowedCodeRule(allowed=["adaptive", "regional"]), SeasonalConsumerLagMetricRequiredCodeRule(message="seasonal consumer lag metric needs this field"), SeasonalConsumerLagMetricAccuracyRangeRule(min=6.8, max=1916.4), SeasonalConsumerLagMetricRequiredCategoryRule(message="seasonal consumer lag metric needs a value")],
    )


class SeasonalConsumerLagMetricStore(Protocol):
    """Keeps seasonal consumer lag metrics by code."""

    def find(self, code: str) -> SeasonalConsumerLagMetric | None: ...

    def save(self, item: SeasonalConsumerLagMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagMetric]: ...


@dataclass
class MemorySeasonalConsumerLagMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagMetric]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagMetric) -> None:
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

    def list(self) -> list[SeasonalConsumerLagMetric]:
        out: list[SeasonalConsumerLagMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_metric_store() -> SeasonalConsumerLagMetricStore:
    return MemorySeasonalConsumerLagMetricStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagMetricStore
    entries: dict[str, SeasonalConsumerLagMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagMetric]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_metric_store(
    inner: MemorySeasonalConsumerLagMetricStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagMetricStore:
    return CachedSeasonalConsumerLagMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagMetricQuery:
    """Selects seasonal consumer lag metrics. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagMetric]) -> list[SeasonalConsumerLagMetric]:
        matched: list[SeasonalConsumerLagMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_metrics(
    store: SeasonalConsumerLagMetricStore,
    query: SeasonalConsumerLagMetricQuery,
) -> list[SeasonalConsumerLagMetric]:
    return query.apply(store.list())


class SeasonalConsumerLagMetricAdjuster(Protocol):
    """One step of the seasonal consumer lag metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float: ...


@dataclass
class FlaggedSeasonalConsumerLagMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalConsumerLagMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalConsumerLagMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalConsumerLagMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalConsumerLagMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalConsumerLagMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConsumerLagMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalConsumerLagMetricEngine:
    """Runs the seasonal consumer lag metric steps in order and keeps a trace of each."""

    steps: list[SeasonalConsumerLagMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalConsumerLagMetric) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[SeasonalConsumerLagMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_consumer_lag_metric_engine(flags: Registry) -> SeasonalConsumerLagMetricEngine:
    return SeasonalConsumerLagMetricEngine(
        steps=[FlaggedSeasonalConsumerLagMetricAdjuster(flags=flags, flag="seasonal-consumer-lag-metric-global", percent=6.1), MinimumSeasonalConsumerLagMetricAdjuster(minimum=48.0), CapSeasonalConsumerLagMetricAdjuster(cap=22197.0), PercentSeasonalConsumerLagMetricAdjuster(percent=13.6), RoundingSeasonalConsumerLagMetricAdjuster(step=0.1), TieredSeasonalConsumerLagMetricAdjuster(bounds=[3192.0, 3266.0, 3282.0], rates=[1.09, 0.83, 0.82])],
        trace=[],
        floor=0.0,
        ceiling=14864.5,
    )


def seasonal_consumer_lag_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82747.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82747.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_consumer_lag_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_seasonal_consumer_lag_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-consumer-lag-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_consumer_lag_metric_code(code: str) -> str:
    """Puts a seasonal consumer lag metric code in its canonical SCLM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLM-"):
        return clean
    return f"SCLM-{clean.replace(' ', '-')}"


def summarize_schema_preferences_for_metric(items: list[SchemaPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_seasonal_consumer_lag_metrics_from_preference(
    items: list[SchemaPreference],
) -> list[SeasonalConsumerLagMetric]:
    out: list[SeasonalConsumerLagMetric] = []
    for item in items:
        derived = new_seasonal_consumer_lag_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_seasonal_consumer_lag_metric(item: SeasonalConsumerLagMetric) -> float:
    return tiered_schema_rule_weight(3, True)
