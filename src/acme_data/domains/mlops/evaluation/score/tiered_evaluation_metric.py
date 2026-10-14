"""Tiered evaluation metrics: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.schedule.adaptive_feature_view_schedule import (
    classify_adaptive_feature_view_schedule,
)
from acme_data.domains.mlops.feature_view.schedule.manual_feature_view_reservation import (
    ManualFeatureViewReservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredEvaluationMetricStatus(StrEnum):
    """Where a tiered evaluation metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredEvaluationMetric:
    """A tiered evaluation metric. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    locale: str
    name: str
    dataset_id: str
    duration_minutes: int
    row_count: int
    channel: str
    status: TieredEvaluationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredEvaluationMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredEvaluationMetricStatus) -> bool:
        match self.status:
            case TieredEvaluationMetricStatus.PROPOSED:
                match next_:
                    case TieredEvaluationMetricStatus.WITHDRAWN:
                        return True
                return False
            case TieredEvaluationMetricStatus.APPROVED:
                match next_:
                    case TieredEvaluationMetricStatus.REJECTED:
                        return True
                return False
            case TieredEvaluationMetricStatus.REJECTED:
                match next_:
                    case TieredEvaluationMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredEvaluationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered evaluation metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered evaluation metric'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.row_count) + float(self.duration_minutes), 2)

    def copy(self) -> TieredEvaluationMetric:
        return TieredEvaluationMetric(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            locale=self.locale,
            name=self.name,
            dataset_id=self.dataset_id,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_evaluation_metric(code: str, label: str) -> TieredEvaluationMetric:
    """Starts a tiered evaluation metric in status proposed."""
    return TieredEvaluationMetric(
        code=code,
        label=label,
        attempts=0,
        locale="",
        name="",
        dataset_id="",
        duration_minutes=0,
        row_count=0,
        channel="",
        status=TieredEvaluationMetricStatus.PROPOSED,
    )


class TieredEvaluationMetricRule(Protocol):
    """A rule a tiered evaluation metric must pass. Check returns its problems, or none."""

    def check(self, item: TieredEvaluationMetric) -> list[str]: ...


@dataclass
class TieredEvaluationMetricAllowedChannelRule:
    allowed: list[str]

    def check(self, item: TieredEvaluationMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is out of range"]
        return []


@dataclass
class TieredEvaluationMetricRequiredNameRule:
    message: str

    def check(self, item: TieredEvaluationMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationMetricNameLengthRule:
    max_length: int

    def check(self, item: TieredEvaluationMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredEvaluationMetricValidator:
    """Runs every rule of a tiered evaluation metric."""

    rules: list[TieredEvaluationMetricRule]

    def validate(self, item: TieredEvaluationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredEvaluationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredEvaluationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_evaluation_metric_validator() -> TieredEvaluationMetricValidator:
    return TieredEvaluationMetricValidator(
        rules=[TieredEvaluationMetricAllowedChannelRule(allowed=[]), TieredEvaluationMetricRequiredNameRule(message="tiered evaluation metric needs an entry"), TieredEvaluationMetricNameLengthRule(max_length=16)],
    )


class TieredEvaluationMetricFactor(Protocol):
    """One step of the tiered evaluation metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float: ...


@dataclass
class MinimumTieredEvaluationMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTieredEvaluationMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredEvaluationMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredEvaluationMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredEvaluationMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredEvaluationMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredEvaluationMetricEngine:
    """Runs the tiered evaluation metric steps in order and keeps a trace of each."""

    steps: list[TieredEvaluationMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredEvaluationMetric) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredEvaluationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_evaluation_metric_engine(flags: Registry) -> TieredEvaluationMetricEngine:
    return TieredEvaluationMetricEngine(
        steps=[MinimumTieredEvaluationMetricAdjuster(minimum=21.1), RoundingTieredEvaluationMetricAdjuster(step=1.0), FlaggedTieredEvaluationMetricAdjuster(flags=flags, flag="tiered-evaluation-metric-batched", percent=-8.2), CapTieredEvaluationMetricAdjuster(cap=34095.0), TieredTieredEvaluationMetricAdjuster(bounds=[1339.0, 2888.0, 8350.0, 8655.0], rates=[1.17, 1.15, 0.87, 0.87])],
        trace=[],
        floor=2.1,
        ceiling=77918.4,
    )


@dataclass
class TieredEvaluationMetricView:
    """How screens and exports show a tiered evaluation metric."""

    code: str
    label: str
    attempts: str
    locale: str
    name_text: str
    dataset_id_text: str
    duration_minutes: str
    row_count_text: str
    channel: str
    status_label: str


def to_tiered_evaluation_metric_view(item: TieredEvaluationMetric) -> TieredEvaluationMetricView:
    return TieredEvaluationMetricView(
        code=item.code,
        label=truncate(item.label, 80),
        attempts=str(item.attempts),
        locale=item.locale,
        name_text=truncate(item.name, 64),
        dataset_id_text=item.dataset_id,
        duration_minutes=str(item.duration_minutes),
        row_count_text=str(item.row_count),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_evaluation_metric_views(items: list[TieredEvaluationMetric]) -> list[TieredEvaluationMetricView]:
    views: list[TieredEvaluationMetricView] = []
    for item in items:
        views.append(to_tiered_evaluation_metric_view(item))
    return views


def sum_tiered_evaluation_metric_view(view: TieredEvaluationMetricView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_attempts) + float(parsed_duration_minutes) + float(parsed_row_count)


@dataclass
class TieredEvaluationMetricReport:
    """Totals of tiered evaluation metrics by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_tiered_evaluation_metric_report(
    title: str,
    items: list[TieredEvaluationMetric],
    clock: Clock,
) -> TieredEvaluationMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredEvaluationMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_evaluation_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_evaluation_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_manual_feature_view_reservations_for_metric(
    items: list[ManualFeatureViewReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_evaluation_metrics_from_reservation(
    items: list[ManualFeatureViewReservation],
) -> list[TieredEvaluationMetric]:
    out: list[TieredEvaluationMetric] = []
    for item in items:
        derived = new_tiered_evaluation_metric(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_tiered_evaluation_metric(item: TieredEvaluationMetric) -> str:
    return classify_adaptive_feature_view_schedule(item.effective_total())
