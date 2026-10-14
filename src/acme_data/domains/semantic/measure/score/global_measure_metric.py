"""Global measure metrics: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.quota.default_dimension_quota import (
    DefaultDimensionQuota,
    normalize_default_dimension_quota_code,
)
from acme_data.domains.semantic.join_path.manual_path_template.legacy_join_path_template import (
    LegacyJoinPathTemplate,
    legacy_join_path_template_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class GlobalMeasureMetricStatus(StrEnum):
    """Where a global measure metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalMeasureMetric:
    """A global measure metric. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    attributes: dict[str, str]
    active: bool
    score: float
    status: GlobalMeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMeasureMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalMeasureMetricStatus) -> bool:
        match self.status:
            case GlobalMeasureMetricStatus.PLANNED:
                return next_ == GlobalMeasureMetricStatus.SCHEDULED
            case GlobalMeasureMetricStatus.SCHEDULED:
                match next_:
                    case GlobalMeasureMetricStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalMeasureMetricStatus.IN_PROGRESS:
                match next_:
                    case GlobalMeasureMetricStatus.COMPLETED | GlobalMeasureMetricStatus.CANCELLED:
                        return True
                return False
            case GlobalMeasureMetricStatus.COMPLETED:
                match next_:
                    case GlobalMeasureMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global measure metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> GlobalMeasureMetric:
        return GlobalMeasureMetric(
            code=self.code,
            name=self.name,
            region=self.region,
            attributes=self.attributes,
            active=self.active,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_measure_metric(code: str, name: str) -> GlobalMeasureMetric:
    """Starts a global measure metric in status planned."""
    return GlobalMeasureMetric(
        code=code,
        name=name,
        region="",
        attributes={},
        active=False,
        score=0.0,
        status=GlobalMeasureMetricStatus.PLANNED,
    )


class GlobalMeasureMetricStore(Protocol):
    """Keeps global measure metrics by code."""

    def find(self, code: str) -> GlobalMeasureMetric | None: ...

    def save(self, item: GlobalMeasureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMeasureMetric]: ...


@dataclass
class MemoryGlobalMeasureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMeasureMetric]
    order: list[str]

    def find(self, code: str) -> GlobalMeasureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMeasureMetric) -> None:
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

    def list(self) -> list[GlobalMeasureMetric]:
        out: list[GlobalMeasureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_measure_metric_store() -> GlobalMeasureMetricStore:
    return MemoryGlobalMeasureMetricStore(items={}, order=[])


@dataclass
class CachedGlobalMeasureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMeasureMetricStore
    entries: dict[str, GlobalMeasureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMeasureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMeasureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMeasureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMeasureMetric]:
        return self.inner.list()


def new_cached_global_measure_metric_store(
    inner: MemoryGlobalMeasureMetricStore,
    ttl: int,
    clock: Clock,
) -> GlobalMeasureMetricStore:
    return CachedGlobalMeasureMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMeasureMetricQuery:
    """Selects global measure metrics. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMeasureMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMeasureMetric]) -> list[GlobalMeasureMetric]:
        matched: list[GlobalMeasureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_measure_metrics(
    store: GlobalMeasureMetricStore,
    query: GlobalMeasureMetricQuery,
) -> list[GlobalMeasureMetric]:
    return query.apply(store.list())


class GlobalMeasureMetricFactor(Protocol):
    """One step of the global measure metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float: ...


@dataclass
class FlaggedGlobalMeasureMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalMeasureMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalMeasureMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionGlobalMeasureMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalMeasureMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMeasureMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalMeasureMetricEngine:
    """Runs the global measure metric steps in order and keeps a trace of each."""

    steps: list[GlobalMeasureMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalMeasureMetric) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalMeasureMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_measure_metric_engine(flags: Registry) -> GlobalMeasureMetricEngine:
    return GlobalMeasureMetricEngine(
        steps=[FlaggedGlobalMeasureMetricAdjuster(flags=flags, flag="global-measure-metric-weighted", percent=-6.1), MinimumGlobalMeasureMetricAdjuster(minimum=14.8), PercentGlobalMeasureMetricAdjuster(percent=-22.7), RegionGlobalMeasureMetricAdjuster(factors={"north": 0.9, "central": 0.96}), RoundingGlobalMeasureMetricAdjuster(step=0.05)],
        trace=[],
        floor=4.8,
        ceiling=27565.4,
    )


@dataclass
class GlobalMeasureMetricView:
    """How screens and exports show a global measure metric."""

    code: str
    name: str
    region: str
    active: str
    score: str
    status_label: str


def to_global_measure_metric_view(item: GlobalMeasureMetric) -> GlobalMeasureMetricView:
    return GlobalMeasureMetricView(
        code=item.code,
        name=item.name,
        region=truncate(item.region, 40),
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_measure_metric_views(items: list[GlobalMeasureMetric]) -> list[GlobalMeasureMetricView]:
    views: list[GlobalMeasureMetricView] = []
    for item in items:
        views.append(to_global_measure_metric_view(item))
    return views


def sum_global_measure_metric_view(view: GlobalMeasureMetricView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def merge_global_measure_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_measure_metric_code(code: str) -> str:
    """Puts a global measure metric code in its canonical GMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GMM-"):
        return clean
    return f"GMM-{clean.replace(' ', '-')}"


def summarize_legacy_join_path_templates_for_metric(items: list[LegacyJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_measure_metrics_from_template(items: list[LegacyJoinPathTemplate]) -> list[GlobalMeasureMetric]:
    out: list[GlobalMeasureMetric] = []
    for item in items:
        derived = new_global_measure_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_global_measure_metric(item: GlobalMeasureMetric) -> float:
    return legacy_join_path_template_weight(3, True)


def summarize_default_dimension_quotas_for_metric(items: list[DefaultDimensionQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_measure_metrics_from_quota(items: list[DefaultDimensionQuota]) -> list[GlobalMeasureMetric]:
    out: list[GlobalMeasureMetric] = []
    for item in items:
        derived = new_global_measure_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_global_measure_metric(item: GlobalMeasureMetric) -> str:
    return normalize_default_dimension_quota_code(item.code)
