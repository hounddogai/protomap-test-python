"""Weighted analysis metrics: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.adaptive_metric_exception.batched_metric_window import (
    BatchedMetricWindow,
    classify_batched_metric_window,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedAnalysisMetricStatus(StrEnum):
    """Where a weighted analysis metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedAnalysisMetric:
    """The record of a weighted analysis metric and its current status."""

    code: str
    title: str
    active: bool
    capacity: int
    locale: str
    sample_rate: float
    status: WeightedAnalysisMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAnalysisMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedAnalysisMetricStatus) -> bool:
        match self.status:
            case WeightedAnalysisMetricStatus.OPEN:
                match next_:
                    case WeightedAnalysisMetricStatus.IN_REVIEW | WeightedAnalysisMetricStatus.RESOLVED:
                        return True
                return False
            case WeightedAnalysisMetricStatus.IN_REVIEW:
                return next_ == WeightedAnalysisMetricStatus.RESOLVED
            case WeightedAnalysisMetricStatus.RESOLVED:
                return next_ == WeightedAnalysisMetricStatus.REOPENED
            case WeightedAnalysisMetricStatus.REOPENED:
                return next_ == WeightedAnalysisMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedAnalysisMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted analysis metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted analysis metric'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) + self.sample_rate, 2)

    def copy(self) -> WeightedAnalysisMetric:
        return WeightedAnalysisMetric(
            code=self.code,
            title=self.title,
            active=self.active,
            capacity=self.capacity,
            locale=self.locale,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_analysis_metric(code: str, title: str) -> WeightedAnalysisMetric:
    """Starts a weighted analysis metric in status open."""
    return WeightedAnalysisMetric(
        code=code,
        title=title,
        active=False,
        capacity=0,
        locale="",
        sample_rate=0.0,
        status=WeightedAnalysisMetricStatus.OPEN,
    )


class WeightedAnalysisMetricRule(Protocol):
    """A rule a weighted analysis metric must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAnalysisMetric) -> list[str]: ...


@dataclass
class WeightedAnalysisMetricRequiredLocaleRule:
    message: str

    def check(self, item: WeightedAnalysisMetric) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisMetricRequiredTitleRule:
    message: str

    def check(self, item: WeightedAnalysisMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisMetricRequiredCodeRule:
    message: str

    def check(self, item: WeightedAnalysisMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAnalysisMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedAnalysisMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class WeightedAnalysisMetricValidator:
    """Runs every rule of a weighted analysis metric."""

    rules: list[WeightedAnalysisMetricRule]

    def validate(self, item: WeightedAnalysisMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAnalysisMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAnalysisMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_analysis_metric_validator() -> WeightedAnalysisMetricValidator:
    return WeightedAnalysisMetricValidator(
        rules=[WeightedAnalysisMetricRequiredLocaleRule(message="weighted analysis metric needs a value"), WeightedAnalysisMetricRequiredTitleRule(message="weighted analysis metric needs an entry"), WeightedAnalysisMetricRequiredCodeRule(message="weighted analysis metric needs this field"), WeightedAnalysisMetricAllowedTitleRule(allowed=["adaptive"])],
    )


class WeightedAnalysisMetricStore(Protocol):
    """Keeps weighted analysis metrics by code."""

    def find(self, code: str) -> WeightedAnalysisMetric | None: ...

    def save(self, item: WeightedAnalysisMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAnalysisMetric]: ...


@dataclass
class MemoryWeightedAnalysisMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAnalysisMetric]
    order: list[str]

    def find(self, code: str) -> WeightedAnalysisMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAnalysisMetric) -> None:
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

    def list(self) -> list[WeightedAnalysisMetric]:
        out: list[WeightedAnalysisMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_analysis_metric_store() -> WeightedAnalysisMetricStore:
    return MemoryWeightedAnalysisMetricStore(items={}, order=[])


@dataclass
class CachedWeightedAnalysisMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAnalysisMetricStore
    entries: dict[str, WeightedAnalysisMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAnalysisMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAnalysisMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAnalysisMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAnalysisMetric]:
        return self.inner.list()


def new_cached_weighted_analysis_metric_store(
    inner: MemoryWeightedAnalysisMetricStore,
    ttl: int,
    clock: Clock,
) -> WeightedAnalysisMetricStore:
    return CachedWeightedAnalysisMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAnalysisMetricQuery:
    """Selects weighted analysis metrics. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAnalysisMetric) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAnalysisMetric]) -> list[WeightedAnalysisMetric]:
        matched: list[WeightedAnalysisMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_analysis_metrics(
    store: WeightedAnalysisMetricStore,
    query: WeightedAnalysisMetricQuery,
) -> list[WeightedAnalysisMetric]:
    return query.apply(store.list())


class WeightedAnalysisMetricFactor(Protocol):
    """One step of the weighted analysis metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float: ...


@dataclass
class LocaleWeightedAnalysisMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedAnalysisMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedAnalysisMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedAnalysisMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedWeightedAnalysisMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedAnalysisMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAnalysisMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedAnalysisMetricEngine:
    """Runs the weighted analysis metric steps in order and keeps a trace of each."""

    steps: list[WeightedAnalysisMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedAnalysisMetric) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedAnalysisMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_analysis_metric_engine(flags: Registry) -> WeightedAnalysisMetricEngine:
    return WeightedAnalysisMetricEngine(
        steps=[LocaleWeightedAnalysisMetricAdjuster(factors={"east": 0.7}), CapWeightedAnalysisMetricAdjuster(cap=24563.0), TieredWeightedAnalysisMetricAdjuster(bounds=[7857.0, 9486.0], rates=[1.07, 0.94]), MinimumWeightedAnalysisMetricAdjuster(minimum=1.6), FlaggedWeightedAnalysisMetricAdjuster(flags=flags, flag="weighted-analysis-metric-batched", percent=4.5), RoundingWeightedAnalysisMetricAdjuster(step=0.05)],
        trace=[],
        floor=0.2,
        ceiling=26755.9,
    )


@dataclass
class WeightedAnalysisMetricView:
    """How screens and exports show a weighted analysis metric."""

    code: str
    title: str
    active_text: str
    capacity: str
    locale_text: str
    sample_rate_text: str
    status_label: str


def to_weighted_analysis_metric_view(item: WeightedAnalysisMetric) -> WeightedAnalysisMetricView:
    return WeightedAnalysisMetricView(
        code=truncate(item.code, 40),
        title=item.title,
        active_text=f"{item.active}",
        capacity=str(item.capacity),
        locale_text=item.locale,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_analysis_metric_views(items: list[WeightedAnalysisMetric]) -> list[WeightedAnalysisMetricView]:
    views: list[WeightedAnalysisMetricView] = []
    for item in items:
        views.append(to_weighted_analysis_metric_view(item))
    return views


def sum_weighted_analysis_metric_view(view: WeightedAnalysisMetricView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_capacity) + parsed_sample_rate


def probe_weighted_analysis_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-analysis-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_analysis_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_analysis_metric_code(code: str) -> str:
    """Puts a weighted analysis metric code in its canonical WAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAM-"):
        return clean
    return f"WAM-{clean.replace(' ', '-')}"


def summarize_batched_metric_windows_for_metric(items: list[BatchedMetricWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_weighted_analysis_metrics_from_window(items: list[BatchedMetricWindow]) -> list[WeightedAnalysisMetric]:
    out: list[WeightedAnalysisMetric] = []
    for item in items:
        derived = new_weighted_analysis_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_weighted_analysis_metric(item: WeightedAnalysisMetric) -> str:
    return classify_batched_metric_window(item.adjusted_exposure())
