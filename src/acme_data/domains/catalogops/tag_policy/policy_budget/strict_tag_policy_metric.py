"""Strict tag policy metrics: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.pending_steward_proposal.default_steward_estimate import (
    DefaultStewardEstimate,
    classify_default_steward_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictTagPolicyMetricStatus(StrEnum):
    """Where a strict tag policy metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictTagPolicyMetric:
    """One strict tag policy metric, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    margin: float
    attributes: dict[str, str]
    country: str
    status: StrictTagPolicyMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictTagPolicyMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictTagPolicyMetricStatus) -> bool:
        match self.status:
            case StrictTagPolicyMetricStatus.NEW:
                return next_ == StrictTagPolicyMetricStatus.QUEUED or next_ == StrictTagPolicyMetricStatus.DONE
            case StrictTagPolicyMetricStatus.QUEUED:
                match next_:
                    case StrictTagPolicyMetricStatus.DONE | StrictTagPolicyMetricStatus.FAILED:
                        return True
                return False
            case StrictTagPolicyMetricStatus.RUNNING:
                match next_:
                    case StrictTagPolicyMetricStatus.DONE | StrictTagPolicyMetricStatus.FAILED:
                        return True
                return False
            case StrictTagPolicyMetricStatus.DONE:
                return next_ == StrictTagPolicyMetricStatus.FAILED
        return False

    def move_to(self, next_: StrictTagPolicyMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict tag policy metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.margin * float(self.version), 2)

    def copy(self) -> StrictTagPolicyMetric:
        return StrictTagPolicyMetric(
            code=self.code,
            name=self.name,
            version=self.version,
            margin=self.margin,
            attributes=self.attributes,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_tag_policy_metric(code: str, name: str) -> StrictTagPolicyMetric:
    """Starts a strict tag policy metric in status new."""
    return StrictTagPolicyMetric(
        code=code,
        name=name,
        version=0,
        margin=0.0,
        attributes={},
        country="",
        status=StrictTagPolicyMetricStatus.NEW,
    )


class StrictTagPolicyMetricStore(Protocol):
    """Keeps strict tag policy metrics by code."""

    def find(self, code: str) -> StrictTagPolicyMetric | None: ...

    def save(self, item: StrictTagPolicyMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictTagPolicyMetric]: ...


@dataclass
class MemoryStrictTagPolicyMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictTagPolicyMetric]
    order: list[str]

    def find(self, code: str) -> StrictTagPolicyMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictTagPolicyMetric) -> None:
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

    def list(self) -> list[StrictTagPolicyMetric]:
        out: list[StrictTagPolicyMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_tag_policy_metric_store() -> StrictTagPolicyMetricStore:
    return MemoryStrictTagPolicyMetricStore(items={}, order=[])


@dataclass
class CachedStrictTagPolicyMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictTagPolicyMetricStore
    entries: dict[str, StrictTagPolicyMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictTagPolicyMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictTagPolicyMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictTagPolicyMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictTagPolicyMetric]:
        return self.inner.list()


def new_cached_strict_tag_policy_metric_store(
    inner: MemoryStrictTagPolicyMetricStore,
    ttl: int,
    clock: Clock,
) -> StrictTagPolicyMetricStore:
    return CachedStrictTagPolicyMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictTagPolicyMetricQuery:
    """Selects strict tag policy metrics. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictTagPolicyMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictTagPolicyMetric]) -> list[StrictTagPolicyMetric]:
        matched: list[StrictTagPolicyMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_tag_policy_metrics(
    store: StrictTagPolicyMetricStore,
    query: StrictTagPolicyMetricQuery,
) -> list[StrictTagPolicyMetric]:
    return query.apply(store.list())


class StrictTagPolicyMetricFactor(Protocol):
    """One step of the strict tag policy metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float: ...


@dataclass
class CapStrictTagPolicyMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictTagPolicyMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictTagPolicyMetricVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumStrictTagPolicyMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryStrictTagPolicyMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictTagPolicyMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictTagPolicyMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictTagPolicyMetricEngine:
    """Runs the strict tag policy metric steps in order and keeps a trace of each."""

    steps: list[StrictTagPolicyMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictTagPolicyMetric) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictTagPolicyMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_tag_policy_metric_engine(flags: Registry) -> StrictTagPolicyMetricEngine:
    return StrictTagPolicyMetricEngine(
        steps=[CapStrictTagPolicyMetricAdjuster(cap=25419.0), FlaggedStrictTagPolicyMetricAdjuster(flags=flags, flag="strict-tag-policy-metric-rolling", percent=-4.4), StrictTagPolicyMetricVersionOffsetAdjuster(weight=0.28), MinimumStrictTagPolicyMetricAdjuster(minimum=9.6), CountryStrictTagPolicyMetricAdjuster(factors={"retail": 1.2, "south": 1.16, "online": 0.9}), RoundingStrictTagPolicyMetricAdjuster(step=1.0)],
        trace=[],
        floor=2.2,
        ceiling=38905.3,
    )


@dataclass
class StrictTagPolicyMetricView:
    """How screens and exports show a strict tag policy metric."""

    code: str
    name: str
    version: str
    margin: str
    country: str
    status_label: str


def to_strict_tag_policy_metric_view(item: StrictTagPolicyMetric) -> StrictTagPolicyMetricView:
    return StrictTagPolicyMetricView(
        code=truncate(item.code, 64),
        name=item.name,
        version=str(item.version),
        margin=format(item.margin, ".2f"),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_strict_tag_policy_metric_views(items: list[StrictTagPolicyMetric]) -> list[StrictTagPolicyMetricView]:
    views: list[StrictTagPolicyMetricView] = []
    for item in items:
        views.append(to_strict_tag_policy_metric_view(item))
    return views


def sum_strict_tag_policy_metric_view(view: StrictTagPolicyMetricView) -> float:
    parsed_version = int(view.version)
    parsed_margin = float(view.margin)
    return float(parsed_version) + parsed_margin


def merge_strict_tag_policy_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_tag_policy_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_default_steward_estimates_for_metric(items: list[DefaultStewardEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_strict_tag_policy_metrics_from_estimate(
    items: list[DefaultStewardEstimate],
) -> list[StrictTagPolicyMetric]:
    out: list[StrictTagPolicyMetric] = []
    for item in items:
        derived = new_strict_tag_policy_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_strict_tag_policy_metric(item: StrictTagPolicyMetric) -> str:
    return classify_default_steward_estimate(item.weighted_value())
