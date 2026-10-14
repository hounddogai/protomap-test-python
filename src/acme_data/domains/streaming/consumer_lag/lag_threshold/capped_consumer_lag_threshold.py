"""Capped consumer lag thresholds: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.manifests.lenient_partition_plan_policy import (
    LenientPartitionPlanPolicy,
    normalize_lenient_partition_plan_policy_code,
)
from acme_data.domains.streaming.topic.window.topic_window import TopicWindow, classify_topic_window
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedConsumerLagThresholdStatus(StrEnum):
    """Where a capped consumer lag threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedConsumerLagThreshold:
    """A capped consumer lag threshold as the consumer lag team keeps it."""

    code: str
    label: str
    quantity: int
    reviewer: str
    grace_days: int
    model_id: str
    phone: str
    name: str
    duration_minutes: int
    status: CappedConsumerLagThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsumerLagThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedConsumerLagThresholdStatus) -> bool:
        match self.status:
            case CappedConsumerLagThresholdStatus.NEW:
                return next_ == CappedConsumerLagThresholdStatus.QUEUED
            case CappedConsumerLagThresholdStatus.QUEUED:
                match next_:
                    case CappedConsumerLagThresholdStatus.FAILED:
                        return True
                return False
            case CappedConsumerLagThresholdStatus.RUNNING:
                return next_ == CappedConsumerLagThresholdStatus.DONE or next_ == CappedConsumerLagThresholdStatus.FAILED
            case CappedConsumerLagThresholdStatus.DONE:
                return next_ == CappedConsumerLagThresholdStatus.FAILED
        return False

    def move_to(self, next_: CappedConsumerLagThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consumer lag threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped consumer lag threshold'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) - float(self.grace_days), 2)

    def copy(self) -> CappedConsumerLagThreshold:
        return CappedConsumerLagThreshold(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            model_id=self.model_id,
            phone=self.phone,
            name=self.name,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_consumer_lag_threshold(code: str, label: str) -> CappedConsumerLagThreshold:
    """Starts a capped consumer lag threshold in status new."""
    return CappedConsumerLagThreshold(
        code=code,
        label=label,
        quantity=0,
        reviewer="",
        grace_days=0,
        model_id="",
        phone="",
        name="",
        duration_minutes=0,
        status=CappedConsumerLagThresholdStatus.NEW,
    )


class CappedConsumerLagThresholdRule(Protocol):
    """A rule a capped consumer lag threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedConsumerLagThreshold) -> list[str]: ...


@dataclass
class CappedConsumerLagThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CappedConsumerLagThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class CappedConsumerLagThresholdGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CappedConsumerLagThreshold) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class CappedConsumerLagThresholdQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedConsumerLagThreshold) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CappedConsumerLagThresholdValidator:
    """Runs every rule of a capped consumer lag threshold."""

    rules: list[CappedConsumerLagThresholdRule]

    def validate(self, item: CappedConsumerLagThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedConsumerLagThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConsumerLagThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_consumer_lag_threshold_validator() -> CappedConsumerLagThresholdValidator:
    return CappedConsumerLagThresholdValidator(
        rules=[CappedConsumerLagThresholdAllowedLabelRule(allowed=["rolling", "primary"]), CappedConsumerLagThresholdGraceDaysRangeRule(min=1000, max=86400), CappedConsumerLagThresholdQuantityRangeRule(min=64, max=255)],
    )


class CappedConsumerLagThresholdFactor(Protocol):
    """One step of the capped consumer lag threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float: ...


@dataclass
class RoundingCappedConsumerLagThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelCappedConsumerLagThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedConsumerLagThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedConsumerLagThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedConsumerLagThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedConsumerLagThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedConsumerLagThresholdEngine:
    """Runs the capped consumer lag threshold steps in order and keeps a trace of each."""

    steps: list[CappedConsumerLagThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedConsumerLagThreshold) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedConsumerLagThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_consumer_lag_threshold_engine(flags: Registry) -> CappedConsumerLagThresholdEngine:
    return CappedConsumerLagThresholdEngine(
        steps=[RoundingCappedConsumerLagThresholdAdjuster(step=1.0), LabelCappedConsumerLagThresholdAdjuster(factors={"west": 1.18}), PercentCappedConsumerLagThresholdAdjuster(percent=2.2), FlaggedCappedConsumerLagThresholdAdjuster(flags=flags, flag="capped-consumer-lag-threshold-strict", percent=9.3), MinimumCappedConsumerLagThresholdAdjuster(minimum=25.3)],
        trace=[],
        floor=1.4,
        ceiling=81478.8,
    )


@dataclass
class CappedConsumerLagThresholdView:
    """How screens and exports show a capped consumer lag threshold."""

    code_text: str
    label_text: str
    quantity: str
    reviewer: str
    grace_days: str
    model_id: str
    phone_text: str
    name: str
    duration_minutes_text: str
    status_label: str


def to_capped_consumer_lag_threshold_view(item: CappedConsumerLagThreshold) -> CappedConsumerLagThresholdView:
    return CappedConsumerLagThresholdView(
        code_text=item.code,
        label_text=item.label,
        quantity=str(item.quantity),
        reviewer=item.reviewer,
        grace_days=str(item.grace_days),
        model_id=item.model_id,
        phone_text=truncate(item.phone, 64),
        name=item.name,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_capped_consumer_lag_threshold_views(
    items: list[CappedConsumerLagThreshold],
) -> list[CappedConsumerLagThresholdView]:
    views: list[CappedConsumerLagThresholdView] = []
    for item in items:
        views.append(to_capped_consumer_lag_threshold_view(item))
    return views


def sum_capped_consumer_lag_threshold_view(view: CappedConsumerLagThresholdView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_quantity) + float(parsed_grace_days) + float(parsed_duration_minutes)


@dataclass
class CappedConsumerLagThresholdReport:
    """Totals of capped consumer lag thresholds by label."""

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


def build_capped_consumer_lag_threshold_report(
    title: str,
    items: list[CappedConsumerLagThreshold],
    clock: Clock,
) -> CappedConsumerLagThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedConsumerLagThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_consumer_lag_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-consumer-lag-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_consumer_lag_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_topic_windows_for_threshold(items: list[TopicWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_capped_consumer_lag_thresholds_from_window(items: list[TopicWindow]) -> list[CappedConsumerLagThreshold]:
    out: list[CappedConsumerLagThreshold] = []
    for item in items:
        derived = new_capped_consumer_lag_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_capped_consumer_lag_threshold(item: CappedConsumerLagThreshold) -> str:
    return classify_topic_window(item.net_load())


def summarize_lenient_partition_plan_policies_for_threshold(
    items: list[LenientPartitionPlanPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_capped_consumer_lag_thresholds_from_policy(
    items: list[LenientPartitionPlanPolicy],
) -> list[CappedConsumerLagThreshold]:
    out: list[CappedConsumerLagThreshold] = []
    for item in items:
        derived = new_capped_consumer_lag_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_capped_consumer_lag_threshold(item: CappedConsumerLagThreshold) -> str:
    return normalize_lenient_partition_plan_policy_code(item.code)
