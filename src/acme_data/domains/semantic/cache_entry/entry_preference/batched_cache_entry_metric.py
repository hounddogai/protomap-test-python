"""Batched cache entry metrics: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.schedule.legacy_join_path_profile import LegacyJoinPathProfile
from acme_data.domains.semantic.join_path.schedule.strict_join_path_threshold import (
    normalize_strict_join_path_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedCacheEntryMetricStatus(StrEnum):
    """Where a batched cache entry metric is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedCacheEntryMetric:
    """The record of a batched cache entry metric and its current status."""

    code: str
    name: str
    channel: str
    pinned: bool
    created_at: int
    model_id: str
    version: int
    external_ref: str
    status: BatchedCacheEntryMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCacheEntryMetricStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedCacheEntryMetricStatus) -> bool:
        match self.status:
            case BatchedCacheEntryMetricStatus.DRAFT:
                return next_ == BatchedCacheEntryMetricStatus.PENDING or next_ == BatchedCacheEntryMetricStatus.ACTIVE
            case BatchedCacheEntryMetricStatus.PENDING:
                return next_ == BatchedCacheEntryMetricStatus.ACTIVE or next_ == BatchedCacheEntryMetricStatus.SUSPENDED
            case BatchedCacheEntryMetricStatus.ACTIVE:
                return next_ == BatchedCacheEntryMetricStatus.SUSPENDED or next_ == BatchedCacheEntryMetricStatus.CLOSED
            case BatchedCacheEntryMetricStatus.SUSPENDED:
                return next_ == BatchedCacheEntryMetricStatus.CLOSED
        return False

    def move_to(self, next_: BatchedCacheEntryMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched cache entry metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'batched cache entry metric'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.version) + float(self.created_at), 2)

    def copy(self) -> BatchedCacheEntryMetric:
        return BatchedCacheEntryMetric(
            code=self.code,
            name=self.name,
            channel=self.channel,
            pinned=self.pinned,
            created_at=self.created_at,
            model_id=self.model_id,
            version=self.version,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_cache_entry_metric(code: str, name: str) -> BatchedCacheEntryMetric:
    """Starts a batched cache entry metric in status draft."""
    return BatchedCacheEntryMetric(
        code=code,
        name=name,
        channel="",
        pinned=False,
        created_at=0,
        model_id="",
        version=0,
        external_ref="",
        status=BatchedCacheEntryMetricStatus.DRAFT,
    )


class BatchedCacheEntryMetricRule(Protocol):
    """A rule a batched cache entry metric must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCacheEntryMetric) -> list[str]: ...


@dataclass
class BatchedCacheEntryMetricChannelLengthRule:
    max_length: int

    def check(self, item: BatchedCacheEntryMetric) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCacheEntryMetricRequiredModelIdRule:
    message: str

    def check(self, item: BatchedCacheEntryMetric) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCacheEntryMetricNameLengthRule:
    max_length: int

    def check(self, item: BatchedCacheEntryMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCacheEntryMetricValidator:
    """Runs every rule of a batched cache entry metric."""

    rules: list[BatchedCacheEntryMetricRule]

    def validate(self, item: BatchedCacheEntryMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCacheEntryMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCacheEntryMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_cache_entry_metric_validator() -> BatchedCacheEntryMetricValidator:
    return BatchedCacheEntryMetricValidator(
        rules=[BatchedCacheEntryMetricChannelLengthRule(max_length=80), BatchedCacheEntryMetricRequiredModelIdRule(message="batched cache entry metric needs a value"), BatchedCacheEntryMetricNameLengthRule(max_length=1000)],
    )


class BatchedCacheEntryMetricModifier(Protocol):
    """One step of the batched cache entry metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float: ...


@dataclass
class TieredBatchedCacheEntryMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedCacheEntryMetricVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedBatchedCacheEntryMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelBatchedCacheEntryMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBatchedCacheEntryMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedCacheEntryMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedCacheEntryMetricEngine:
    """Runs the batched cache entry metric steps in order and keeps a trace of each."""

    steps: list[BatchedCacheEntryMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedCacheEntryMetric) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCacheEntryMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_cache_entry_metric_engine(flags: Registry) -> BatchedCacheEntryMetricEngine:
    return BatchedCacheEntryMetricEngine(
        steps=[TieredBatchedCacheEntryMetricAdjuster(bounds=[5232.0, 5753.0, 9261.0], rates=[0.88, 0.93, 0.8]), BatchedCacheEntryMetricVersionOffsetAdjuster(weight=1.53), FlaggedBatchedCacheEntryMetricAdjuster(flags=flags, flag="batched-cache-entry-metric-regional", percent=9.2), ChannelBatchedCacheEntryMetricAdjuster(factors={"online": 0.98}), PercentBatchedCacheEntryMetricAdjuster(percent=19.1)],
        trace=[],
        floor=0.4,
        ceiling=53824.3,
    )


@dataclass
class BatchedCacheEntryMetricView:
    """How screens and exports show a batched cache entry metric."""

    code: str
    name: str
    channel: str
    pinned: str
    created_at_text: str
    model_id_text: str
    version_text: str
    external_ref: str
    status_label: str


def to_batched_cache_entry_metric_view(item: BatchedCacheEntryMetric) -> BatchedCacheEntryMetricView:
    return BatchedCacheEntryMetricView(
        code=item.code,
        name=truncate(item.name, 120),
        channel=truncate(item.channel, 120),
        pinned=f"{item.pinned}",
        created_at_text=str(item.created_at),
        model_id_text=item.model_id,
        version_text=str(item.version),
        external_ref=truncate(item.external_ref, 80),
        status_label=f"{item.status}".upper(),
    )


def to_batched_cache_entry_metric_views(items: list[BatchedCacheEntryMetric]) -> list[BatchedCacheEntryMetricView]:
    views: list[BatchedCacheEntryMetricView] = []
    for item in items:
        views.append(to_batched_cache_entry_metric_view(item))
    return views


def sum_batched_cache_entry_metric_view(view: BatchedCacheEntryMetricView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_version = int(view.version_text)
    return float(parsed_created_at) + float(parsed_version)


@dataclass
class BatchedCacheEntryMetricReport:
    """Totals of batched cache entry metrics by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_cache_entry_metric_report(
    title: str,
    items: list[BatchedCacheEntryMetric],
    clock: Clock,
) -> BatchedCacheEntryMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedCacheEntryMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_cache_entry_metric_code(code: str) -> str:
    """Puts a batched cache entry metric code in its canonical BCEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCEM-"):
        return clean
    return f"BCEM-{clean.replace(' ', '-')}"


def batched_cache_entry_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_join_path_profiles_for_metric(items: list[LegacyJoinPathProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_batched_cache_entry_metrics_from_profile(
    items: list[LegacyJoinPathProfile],
) -> list[BatchedCacheEntryMetric]:
    out: list[BatchedCacheEntryMetric] = []
    for item in items:
        derived = new_batched_cache_entry_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_batched_cache_entry_metric(item: BatchedCacheEntryMetric) -> str:
    return normalize_strict_join_path_threshold_code(item.code)
