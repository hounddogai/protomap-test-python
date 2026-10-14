"""Dimension metrics: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.assignment.join_path_assignment import (
    JoinPathAssignment,
    join_path_assignment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DimensionMetricStatus(StrEnum):
    """Where a dimension metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DimensionMetric:
    """The record of a dimension metric and its current status."""

    code: str
    title: str
    feature_name: str
    duration_minutes: int
    unit: str
    approved: bool
    channel: str
    revision: int
    segment: str
    status: DimensionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DimensionMetricStatus) -> bool:
        match self.status:
            case DimensionMetricStatus.PROPOSED:
                match next_:
                    case DimensionMetricStatus.APPROVED:
                        return True
                return False
            case DimensionMetricStatus.APPROVED:
                return next_ == DimensionMetricStatus.REJECTED or next_ == DimensionMetricStatus.WITHDRAWN
            case DimensionMetricStatus.REJECTED:
                match next_:
                    case DimensionMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.revision), 2)

    def copy(self) -> DimensionMetric:
        return DimensionMetric(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            duration_minutes=self.duration_minutes,
            unit=self.unit,
            approved=self.approved,
            channel=self.channel,
            revision=self.revision,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_dimension_metric(code: str, title: str) -> DimensionMetric:
    """Starts a dimension metric in status proposed."""
    return DimensionMetric(
        code=code,
        title=title,
        feature_name="",
        duration_minutes=0,
        unit="",
        approved=False,
        channel="",
        revision=0,
        segment="",
        status=DimensionMetricStatus.PROPOSED,
    )


class DimensionMetricRule(Protocol):
    """A rule a dimension metric must pass. Check returns its problems, or none."""

    def check(self, item: DimensionMetric) -> list[str]: ...


@dataclass
class DimensionMetricRequiredFeatureNameRule:
    message: str

    def check(self, item: DimensionMetric) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMetricCodePrefixRule:
    prefix: str

    def check(self, item: DimensionMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionMetricRequiredUnitRule:
    message: str

    def check(self, item: DimensionMetric) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMetricCodeLengthRule:
    max_length: int

    def check(self, item: DimensionMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionMetricUnitLengthRule:
    max_length: int

    def check(self, item: DimensionMetric) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionMetricValidator:
    """Runs every rule of a dimension metric."""

    rules: list[DimensionMetricRule]

    def validate(self, item: DimensionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_metric_validator() -> DimensionMetricValidator:
    return DimensionMetricValidator(
        rules=[DimensionMetricRequiredFeatureNameRule(message="dimension metric needs an entry"), DimensionMetricCodePrefixRule(prefix="REF"), DimensionMetricRequiredUnitRule(message="dimension metric needs an entry"), DimensionMetricCodeLengthRule(max_length=1000), DimensionMetricUnitLengthRule(max_length=86400)],
    )


class DimensionMetricStore(Protocol):
    """Keeps dimension metrics by code."""

    def find(self, code: str) -> DimensionMetric | None: ...

    def save(self, item: DimensionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionMetric]: ...


@dataclass
class MemoryDimensionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionMetric]
    order: list[str]

    def find(self, code: str) -> DimensionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionMetric) -> None:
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

    def list(self) -> list[DimensionMetric]:
        out: list[DimensionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_metric_store() -> DimensionMetricStore:
    return MemoryDimensionMetricStore(items={}, order=[])


@dataclass
class CachedDimensionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionMetricStore
    entries: dict[str, DimensionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionMetric]:
        return self.inner.list()


def new_cached_dimension_metric_store(
    inner: MemoryDimensionMetricStore,
    ttl: int,
    clock: Clock,
) -> DimensionMetricStore:
    return CachedDimensionMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionMetricQuery:
    """Selects dimension metrics. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionMetric) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionMetric]) -> list[DimensionMetric]:
        matched: list[DimensionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_metrics(store: DimensionMetricStore, query: DimensionMetricQuery) -> list[DimensionMetric]:
    return query.apply(store.list())


class DimensionMetricFactor(Protocol):
    """One step of the dimension metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionMetric, value: float) -> float: ...


@dataclass
class DimensionMetricRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DimensionMetric, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapDimensionMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDimensionMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDimensionMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DimensionMetricEngine:
    """Runs the dimension metric steps in order and keeps a trace of each."""

    steps: list[DimensionMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionMetric) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[DimensionMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_metric_engine() -> DimensionMetricEngine:
    return DimensionMetricEngine(
        steps=[DimensionMetricRevisionOffsetAdjuster(weight=0.58), CapDimensionMetricAdjuster(cap=17031.0), MinimumDimensionMetricAdjuster(minimum=17.9), TieredDimensionMetricAdjuster(bounds=[3870.0, 7222.0, 9807.0], rates=[1.07, 0.89, 1.07])],
        trace=[],
        floor=0.3,
        ceiling=52187.3,
    )


def dimension_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def dimension_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_dimension_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_dimension_metric_code(code: str) -> str:
    """Puts a dimension metric code in its canonical DM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DM-"):
        return clean
    return f"DM-{clean.replace(' ', '-')}"


def summarize_join_path_assignments_for_metric(items: list[JoinPathAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dimension_metrics_from_assignment(items: list[JoinPathAssignment]) -> list[DimensionMetric]:
    out: list[DimensionMetric] = []
    for item in items:
        derived = new_dimension_metric(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_dimension_metric(item: DimensionMetric) -> float:
    return join_path_assignment_weight(3, True)
