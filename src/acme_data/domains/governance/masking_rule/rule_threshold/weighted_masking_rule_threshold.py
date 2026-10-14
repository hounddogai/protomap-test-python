"""Weighted masking rule thresholds: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.scheduled_audit_review.pending_audit_review import PendingAuditReview
from acme_data.domains.governance.audit.scheduled_audit_review.weighted_audit_request import (
    normalize_weighted_audit_request_code,
)
from acme_data.domains.governance.retention.retention_rule.capped_retention_variance import (
    classify_capped_retention_variance,
)
from acme_data.domains.governance.retention.retention_rule.lenient_retention_metric import LenientRetentionMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMaskingRuleThresholdStatus(StrEnum):
    """Where a weighted masking rule threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedMaskingRuleThreshold:
    """The record of a weighted masking rule threshold and its current status."""

    code: str
    title: str
    feature_name: str
    limit: int
    maximum: float
    minimum: float
    column: str
    external_ref: str
    drift: float
    status: WeightedMaskingRuleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMaskingRuleThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedMaskingRuleThresholdStatus) -> bool:
        match self.status:
            case WeightedMaskingRuleThresholdStatus.PLANNED:
                match next_:
                    case WeightedMaskingRuleThresholdStatus.SCHEDULED:
                        return True
                return False
            case WeightedMaskingRuleThresholdStatus.SCHEDULED:
                return next_ == WeightedMaskingRuleThresholdStatus.IN_PROGRESS or next_ == WeightedMaskingRuleThresholdStatus.COMPLETED
            case WeightedMaskingRuleThresholdStatus.IN_PROGRESS:
                match next_:
                    case WeightedMaskingRuleThresholdStatus.COMPLETED | WeightedMaskingRuleThresholdStatus.CANCELLED:
                        return True
                return False
            case WeightedMaskingRuleThresholdStatus.COMPLETED:
                match next_:
                    case WeightedMaskingRuleThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedMaskingRuleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted masking rule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.maximum + self.drift, 2)

    def copy(self) -> WeightedMaskingRuleThreshold:
        return WeightedMaskingRuleThreshold(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            limit=self.limit,
            maximum=self.maximum,
            minimum=self.minimum,
            column=self.column,
            external_ref=self.external_ref,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_masking_rule_threshold(code: str, title: str) -> WeightedMaskingRuleThreshold:
    """Starts a weighted masking rule threshold in status planned."""
    return WeightedMaskingRuleThreshold(
        code=code,
        title=title,
        feature_name="",
        limit=0,
        maximum=0.0,
        minimum=0.0,
        column="",
        external_ref="",
        drift=0.0,
        status=WeightedMaskingRuleThresholdStatus.PLANNED,
    )


class WeightedMaskingRuleThresholdRule(Protocol):
    """A rule a weighted masking rule threshold must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]: ...


@dataclass
class WeightedMaskingRuleThresholdDriftRangeRule:
    min: float
    max: float

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class WeightedMaskingRuleThresholdMinimumRangeRule:
    min: float
    max: float

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedMaskingRuleThresholdCodePrefixRule:
    prefix: str

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedMaskingRuleThresholdCodeLengthRule:
    max_length: int

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMaskingRuleThresholdLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class WeightedMaskingRuleThresholdRequiredCodeRule:
    message: str

    def check(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMaskingRuleThresholdValidator:
    """Runs every rule of a weighted masking rule threshold."""

    rules: list[WeightedMaskingRuleThresholdRule]

    def validate(self, item: WeightedMaskingRuleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedMaskingRuleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMaskingRuleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_masking_rule_threshold_validator() -> WeightedMaskingRuleThresholdValidator:
    return WeightedMaskingRuleThresholdValidator(
        rules=[WeightedMaskingRuleThresholdDriftRangeRule(min=5.8, max=1819.1), WeightedMaskingRuleThresholdMinimumRangeRule(min=3.2, max=550.7), WeightedMaskingRuleThresholdCodePrefixRule(prefix="OPS"), WeightedMaskingRuleThresholdCodeLengthRule(max_length=64), WeightedMaskingRuleThresholdLimitRangeRule(min=255, max=255), WeightedMaskingRuleThresholdRequiredCodeRule(message="weighted masking rule threshold needs this field")],
    )


class WeightedMaskingRuleThresholdModifier(Protocol):
    """One step of the weighted masking rule threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float: ...


@dataclass
class FlaggedWeightedMaskingRuleThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedMaskingRuleThresholdLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TitleWeightedMaskingRuleThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedMaskingRuleThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedMaskingRuleThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedMaskingRuleThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedMaskingRuleThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedMaskingRuleThresholdEngine:
    """Runs the weighted masking rule threshold steps in order and keeps a trace of each."""

    steps: list[WeightedMaskingRuleThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedMaskingRuleThreshold) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedMaskingRuleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_masking_rule_threshold_engine(flags: Registry) -> WeightedMaskingRuleThresholdEngine:
    return WeightedMaskingRuleThresholdEngine(
        steps=[FlaggedWeightedMaskingRuleThresholdAdjuster(flags=flags, flag="weighted-masking-rule-threshold-global", percent=2.6), WeightedMaskingRuleThresholdLimitOffsetAdjuster(weight=1.18), TitleWeightedMaskingRuleThresholdAdjuster(factors={"north": 1.32, "central": 1.35}), RoundingWeightedMaskingRuleThresholdAdjuster(step=1.0), CapWeightedMaskingRuleThresholdAdjuster(cap=15814.0), PercentWeightedMaskingRuleThresholdAdjuster(percent=-9.6)],
        trace=[],
        floor=1.5,
        ceiling=49808.3,
    )


@dataclass
class WeightedMaskingRuleThresholdView:
    """How screens and exports show a weighted masking rule threshold."""

    code_text: str
    title_text: str
    feature_name: str
    limit: str
    maximum: str
    minimum: str
    column_text: str
    external_ref: str
    drift: str
    status_label: str


def to_weighted_masking_rule_threshold_view(item: WeightedMaskingRuleThreshold) -> WeightedMaskingRuleThresholdView:
    return WeightedMaskingRuleThresholdView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        feature_name=truncate(item.feature_name, 64),
        limit=str(item.limit),
        maximum=format(item.maximum, ".2f"),
        minimum=format(item.minimum, ".2f"),
        column_text=item.column,
        external_ref=item.external_ref,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_masking_rule_threshold_views(
    items: list[WeightedMaskingRuleThreshold],
) -> list[WeightedMaskingRuleThresholdView]:
    views: list[WeightedMaskingRuleThresholdView] = []
    for item in items:
        views.append(to_weighted_masking_rule_threshold_view(item))
    return views


def sum_weighted_masking_rule_threshold_view(view: WeightedMaskingRuleThresholdView) -> float:
    parsed_limit = int(view.limit)
    parsed_maximum = float(view.maximum)
    parsed_minimum = float(view.minimum)
    return float(parsed_limit) + parsed_maximum + parsed_minimum


@dataclass
class WeightedMaskingRuleThresholdReport:
    """Totals of weighted masking rule thresholds by title."""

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


def build_weighted_masking_rule_threshold_report(
    title: str,
    items: list[WeightedMaskingRuleThreshold],
    clock: Clock,
) -> WeightedMaskingRuleThresholdReport:
    groups: dict[str, list[WeightedMaskingRuleThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMaskingRuleThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return WeightedMaskingRuleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_masking_rule_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def weighted_masking_rule_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_audit_reviews_for_threshold(items: list[PendingAuditReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_weighted_masking_rule_thresholds_from_review(
    items: list[PendingAuditReview],
) -> list[WeightedMaskingRuleThreshold]:
    out: list[WeightedMaskingRuleThreshold] = []
    for item in items:
        derived = new_weighted_masking_rule_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_weighted_masking_rule_threshold(item: WeightedMaskingRuleThreshold) -> str:
    return normalize_weighted_audit_request_code(item.code)


def summarize_lenient_retention_metrics_for_threshold(items: list[LenientRetentionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_weighted_masking_rule_thresholds_from_metric(
    items: list[LenientRetentionMetric],
) -> list[WeightedMaskingRuleThreshold]:
    out: list[WeightedMaskingRuleThreshold] = []
    for item in items:
        derived = new_weighted_masking_rule_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_weighted_masking_rule_threshold(item: WeightedMaskingRuleThreshold) -> str:
    return classify_capped_retention_variance(item.effective_value())
