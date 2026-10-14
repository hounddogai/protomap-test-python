"""Tiered analysis metrics: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.claim.adaptive_metric_segment import adaptive_metric_segment_weight
from acme_data.domains.experimentation.metric.claim.metric_window import MetricWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredAnalysisMetricStatus(StrEnum):
    """Where a tiered analysis metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredAnalysisMetric:
    """A tiered analysis metric as the analysis team keeps it."""

    code: str
    title: str
    window_days: int
    created_at: int
    row_count: int
    amount: float
    starts_at: int
    external_ref: str
    description: str
    contact_email: str
    status: TieredAnalysisMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisMetricStatus) -> bool:
        match self.status:
            case TieredAnalysisMetricStatus.REQUESTED:
                match next_:
                    case TieredAnalysisMetricStatus.REVOKED | TieredAnalysisMetricStatus.EXPIRED:
                        return True
                return False
            case TieredAnalysisMetricStatus.GRANTED:
                return next_ == TieredAnalysisMetricStatus.REVOKED
            case TieredAnalysisMetricStatus.REVOKED:
                match next_:
                    case TieredAnalysisMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredAnalysisMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) * float(self.row_count), 2)

    def copy(self) -> TieredAnalysisMetric:
        return TieredAnalysisMetric(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            created_at=self.created_at,
            row_count=self.row_count,
            amount=self.amount,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            description=self.description,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_analysis_metric(code: str, title: str) -> TieredAnalysisMetric:
    """Starts a tiered analysis metric in status requested."""
    return TieredAnalysisMetric(
        code=code,
        title=title,
        window_days=0,
        created_at=0,
        row_count=0,
        amount=0.0,
        starts_at=0,
        external_ref="",
        description="",
        contact_email="",
        status=TieredAnalysisMetricStatus.REQUESTED,
    )


class TieredAnalysisMetricRule(Protocol):
    """A rule a tiered analysis metric must pass. Check returns its problems, or none."""

    def check(self, item: TieredAnalysisMetric) -> list[str]: ...


@dataclass
class TieredAnalysisMetricRequiredCodeRule:
    message: str

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAnalysisMetricAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class TieredAnalysisMetricCodeLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisMetricWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredAnalysisMetricDescriptionLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisMetricRequiredExternalRefRule:
    message: str

    def check(self, item: TieredAnalysisMetric) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAnalysisMetricValidator:
    """Runs every rule of a tiered analysis metric."""

    rules: list[TieredAnalysisMetricRule]

    def validate(self, item: TieredAnalysisMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAnalysisMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAnalysisMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_analysis_metric_validator() -> TieredAnalysisMetricValidator:
    return TieredAnalysisMetricValidator(
        rules=[TieredAnalysisMetricRequiredCodeRule(message="tiered analysis metric needs this field"), TieredAnalysisMetricAllowedDescriptionRule(allowed=["strict", "fallback", "lenient"]), TieredAnalysisMetricCodeLengthRule(max_length=3600), TieredAnalysisMetricWindowDaysRangeRule(min=80, max=255), TieredAnalysisMetricDescriptionLengthRule(max_length=255), TieredAnalysisMetricRequiredExternalRefRule(message="tiered analysis metric needs a value")],
    )


class TieredAnalysisMetricStep(Protocol):
    """One step of the tiered analysis metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAnalysisMetric, value: float) -> float: ...


@dataclass
class RoundingTieredAnalysisMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredAnalysisMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleTieredAnalysisMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredAnalysisMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredAnalysisMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredAnalysisMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredAnalysisMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAnalysisMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAnalysisMetricEngine:
    """Runs the tiered analysis metric steps in order and keeps a trace of each."""

    steps: list[TieredAnalysisMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredAnalysisMetric) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TieredAnalysisMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_analysis_metric_engine() -> TieredAnalysisMetricEngine:
    return TieredAnalysisMetricEngine(
        steps=[RoundingTieredAnalysisMetricAdjuster(step=1.0), TitleTieredAnalysisMetricAdjuster(factors={"online": 0.84}), MinimumTieredAnalysisMetricAdjuster(minimum=25.5), CapTieredAnalysisMetricAdjuster(cap=4098.0)],
        trace=[],
        floor=4.9,
        ceiling=91543.0,
    )


@dataclass
class TieredAnalysisMetricView:
    """How screens and exports show a tiered analysis metric."""

    code: str
    title: str
    window_days_text: str
    created_at: str
    row_count: str
    amount: str
    starts_at: str
    external_ref: str
    description_text: str
    contact_email: str
    status_label: str


def to_tiered_analysis_metric_view(item: TieredAnalysisMetric) -> TieredAnalysisMetricView:
    return TieredAnalysisMetricView(
        code=item.code,
        title=item.title,
        window_days_text=str(item.window_days),
        created_at=str(item.created_at),
        row_count=str(item.row_count),
        amount=format(item.amount, ".2f"),
        starts_at=str(item.starts_at),
        external_ref=truncate(item.external_ref, 40),
        description_text=item.description,
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_analysis_metric_views(items: list[TieredAnalysisMetric]) -> list[TieredAnalysisMetricView]:
    views: list[TieredAnalysisMetricView] = []
    for item in items:
        views.append(to_tiered_analysis_metric_view(item))
    return views


def sum_tiered_analysis_metric_view(view: TieredAnalysisMetricView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_created_at = int(view.created_at)
    parsed_row_count = int(view.row_count)
    return float(parsed_window_days) + float(parsed_created_at) + float(parsed_row_count)


@dataclass
class TieredAnalysisMetricReport:
    """Totals of tiered analysis metrics by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_analysis_metric_report(
    title: str,
    items: list[TieredAnalysisMetric],
    clock: Clock,
) -> TieredAnalysisMetricReport:
    groups: dict[str, list[TieredAnalysisMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredAnalysisMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TieredAnalysisMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_analysis_metric(score: float) -> str:
    """Names the band a tiered analysis metric score falls in."""
    if score < 45.7:
        return "watch"
    if score < 64.4:
        return "high"
    return "medium"


def probe_tiered_analysis_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-analysis-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_windows_for_metric(items: list[MetricWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_tiered_analysis_metrics_from_window(items: list[MetricWindow]) -> list[TieredAnalysisMetric]:
    out: list[TieredAnalysisMetric] = []
    for item in items:
        derived = new_tiered_analysis_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_tiered_analysis_metric(item: TieredAnalysisMetric) -> float:
    return adaptive_metric_segment_weight(8, True)
