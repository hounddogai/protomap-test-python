"""Fallback metric plans: the record, its calculation, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.threshold.analysis_cycle import classify_analysis_cycle
from acme_data.domains.experimentation.analysis.threshold.manual_analysis_estimate import ManualAnalysisEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackMetricPlanStatus(StrEnum):
    """Where a fallback metric plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackMetricPlan:
    """The record of a fallback metric plan and its current status."""

    code: str
    label: str
    bytes_scanned: int
    partition: str
    null_ratio: float
    status: FallbackMetricPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMetricPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackMetricPlanStatus) -> bool:
        match self.status:
            case FallbackMetricPlanStatus.OPEN:
                return next_ == FallbackMetricPlanStatus.RESOLVED or next_ == FallbackMetricPlanStatus.REOPENED
            case FallbackMetricPlanStatus.IN_REVIEW:
                match next_:
                    case FallbackMetricPlanStatus.RESOLVED | FallbackMetricPlanStatus.ARCHIVED:
                        return True
                return False
            case FallbackMetricPlanStatus.RESOLVED:
                return next_ == FallbackMetricPlanStatus.REOPENED
            case FallbackMetricPlanStatus.REOPENED:
                match next_:
                    case FallbackMetricPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMetricPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback metric plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback metric plan'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) * self.null_ratio, 2)

    def copy(self) -> FallbackMetricPlan:
        return FallbackMetricPlan(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_metric_plan(code: str, label: str) -> FallbackMetricPlan:
    """Starts a fallback metric plan in status open."""
    return FallbackMetricPlan(
        code=code,
        label=label,
        bytes_scanned=0,
        partition="",
        null_ratio=0.0,
        status=FallbackMetricPlanStatus.OPEN,
    )


class FallbackMetricPlanStep(Protocol):
    """One step of the fallback metric plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMetricPlan, value: float) -> float: ...


@dataclass
class CapFallbackMetricPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMetricPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentFallbackMetricPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMetricPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackMetricPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackMetricPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackMetricPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackMetricPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackMetricPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMetricPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackMetricPlanEngine:
    """Runs the fallback metric plan steps in order and keeps a trace of each."""

    steps: list[FallbackMetricPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMetricPlan) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[FallbackMetricPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_metric_plan_engine(flags: Registry) -> FallbackMetricPlanEngine:
    return FallbackMetricPlanEngine(
        steps=[CapFallbackMetricPlanAdjuster(cap=12845.0), PercentFallbackMetricPlanAdjuster(percent=-1.8), TieredFallbackMetricPlanAdjuster(bounds=[1504.0, 2572.0], rates=[1.12, 0.98]), FlaggedFallbackMetricPlanAdjuster(flags=flags, flag="fallback-metric-plan-seasonal", percent=-6.7), RoundingFallbackMetricPlanAdjuster(step=0.5)],
        trace=[],
        floor=3.8,
        ceiling=7519.9,
    )


@dataclass
class FallbackMetricPlanReport:
    """Totals of fallback metric plans by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_metric_plan_report(
    title: str,
    items: list[FallbackMetricPlan],
    clock: Clock,
) -> FallbackMetricPlanReport:
    groups: dict[str, list[FallbackMetricPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackMetricPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return FallbackMetricPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_metric_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_metric_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_fallback_metric_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-metric-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_metric_plan(score: float) -> str:
    """Names the band a fallback metric plan score falls in."""
    if score < 38.1:
        return "ok"
    if score < 55.8:
        return "minimal"
    if score < 74.7:
        return "elevated"
    if score < 75.1:
        return "high"
    return "critical"


def summarize_manual_analysis_estimates_for_plan(items: list[ManualAnalysisEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_fallback_metric_plans_from_estimate(items: list[ManualAnalysisEstimate]) -> list[FallbackMetricPlan]:
    out: list[FallbackMetricPlan] = []
    for item in items:
        derived = new_fallback_metric_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_fallback_metric_plan(item: FallbackMetricPlan) -> str:
    return classify_analysis_cycle(item.adjusted_load())
