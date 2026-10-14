"""Metric thresholds: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MetricThresholdStatus(StrEnum):
    """Where a metric threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MetricThreshold:
    """A metric threshold. Its code is unique within a tenant."""

    code: str
    label: str
    dataset_id: str
    expires_at: int
    discount: float
    region: str
    window_days: int
    maximum: float
    phone: str
    row_count: int
    status: MetricThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MetricThresholdStatus) -> bool:
        match self.status:
            case MetricThresholdStatus.REQUESTED:
                match next_:
                    case MetricThresholdStatus.GRANTED | MetricThresholdStatus.EXPIRED:
                        return True
                return False
            case MetricThresholdStatus.GRANTED:
                match next_:
                    case MetricThresholdStatus.REVOKED:
                        return True
                return False
            case MetricThresholdStatus.REVOKED:
                return next_ == MetricThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: MetricThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.expires_at) * self.discount, 2)

    def copy(self) -> MetricThreshold:
        return MetricThreshold(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            discount=self.discount,
            region=self.region,
            window_days=self.window_days,
            maximum=self.maximum,
            phone=self.phone,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_metric_threshold(code: str, label: str) -> MetricThreshold:
    """Starts a metric threshold in status requested."""
    return MetricThreshold(
        code=code,
        label=label,
        dataset_id="",
        expires_at=0,
        discount=0.0,
        region="",
        window_days=0,
        maximum=0.0,
        phone="",
        row_count=0,
        status=MetricThresholdStatus.REQUESTED,
    )


class MetricThresholdRule(Protocol):
    """A rule a metric threshold must pass. Check returns its problems, or none."""

    def check(self, item: MetricThreshold) -> list[str]: ...


@dataclass
class MetricThresholdRequiredDatasetIdRule:
    message: str

    def check(self, item: MetricThreshold) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricThresholdRegionLengthRule:
    max_length: int

    def check(self, item: MetricThreshold) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricThresholdCodeLengthRule:
    max_length: int

    def check(self, item: MetricThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricThresholdMaximumRangeRule:
    min: float
    max: float

    def check(self, item: MetricThreshold) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class MetricThresholdValidator:
    """Runs every rule of a metric threshold."""

    rules: list[MetricThresholdRule]

    def validate(self, item: MetricThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_threshold_validator() -> MetricThresholdValidator:
    return MetricThresholdValidator(
        rules=[MetricThresholdRequiredDatasetIdRule(message="metric threshold needs an entry"), MetricThresholdRegionLengthRule(max_length=32), MetricThresholdCodeLengthRule(max_length=32), MetricThresholdMaximumRangeRule(min=4.6, max=2791.2)],
    )


class MetricThresholdStore(Protocol):
    """Keeps metric thresholds by code."""

    def find(self, code: str) -> MetricThreshold | None: ...

    def save(self, item: MetricThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricThreshold]: ...


@dataclass
class MemoryMetricThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricThreshold]
    order: list[str]

    def find(self, code: str) -> MetricThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricThreshold) -> None:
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

    def list(self) -> list[MetricThreshold]:
        out: list[MetricThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_threshold_store() -> MetricThresholdStore:
    return MemoryMetricThresholdStore(items={}, order=[])


@dataclass
class CachedMetricThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricThresholdStore
    entries: dict[str, MetricThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricThreshold]:
        return self.inner.list()


def new_cached_metric_threshold_store(
    inner: MemoryMetricThresholdStore,
    ttl: int,
    clock: Clock,
) -> MetricThresholdStore:
    return CachedMetricThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricThresholdQuery:
    """Selects metric thresholds. Empty fields match all."""

    region: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricThreshold]) -> list[MetricThreshold]:
        matched: list[MetricThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_thresholds(store: MetricThresholdStore, query: MetricThresholdQuery) -> list[MetricThreshold]:
    return query.apply(store.list())


class MetricThresholdFactor(Protocol):
    """One step of the metric threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricThreshold, value: float) -> float: ...


@dataclass
class RoundingMetricThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MetricThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMetricThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionMetricThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MetricThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MetricThresholdEngine:
    """Runs the metric threshold steps in order and keeps a trace of each."""

    steps: list[MetricThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricThreshold) -> float:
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

    def evaluate_all(self, items: list[MetricThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_threshold_engine(flags: Registry) -> MetricThresholdEngine:
    return MetricThresholdEngine(
        steps=[RoundingMetricThresholdAdjuster(step=0.25), FlaggedMetricThresholdAdjuster(flags=flags, flag="metric-threshold-lenient", percent=-7.9), RegionMetricThresholdAdjuster(factors={"north": 1.18})],
        trace=[],
        floor=0.9,
        ceiling=99968.9,
    )


def probe_metric_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_threshold_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_metric_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_metric_threshold(score: float) -> str:
    """Names the band a metric threshold score falls in."""
    if score < 67.3:
        return "elevated"
    if score < 73.7:
        return "low"
    return "high"
