"""Lenient analysis thresholds: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_claim.experiment_estimate import ExperimentEstimate
from acme_data.domains.experimentation.experiment.experiment_claim.primary_experiment_notice import (
    primary_experiment_notice_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientAnalysisThresholdStatus(StrEnum):
    """Where a lenient analysis threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientAnalysisThreshold:
    """A lenient analysis threshold. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    ratio: float
    window_days: int
    priority: int
    partition: str
    created_at: int
    cost: float
    ceiling: float
    status: LenientAnalysisThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAnalysisThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientAnalysisThresholdStatus) -> bool:
        match self.status:
            case LenientAnalysisThresholdStatus.CREATED:
                return next_ == LenientAnalysisThresholdStatus.VALIDATED or next_ == LenientAnalysisThresholdStatus.PUBLISHED
            case LenientAnalysisThresholdStatus.VALIDATED:
                return next_ == LenientAnalysisThresholdStatus.RETIRED
            case LenientAnalysisThresholdStatus.PUBLISHED:
                match next_:
                    case LenientAnalysisThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAnalysisThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient analysis threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.ratio * float(self.window_days), 2)

    def copy(self) -> LenientAnalysisThreshold:
        return LenientAnalysisThreshold(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            ratio=self.ratio,
            window_days=self.window_days,
            priority=self.priority,
            partition=self.partition,
            created_at=self.created_at,
            cost=self.cost,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_analysis_threshold(code: str, label: str) -> LenientAnalysisThreshold:
    """Starts a lenient analysis threshold in status created."""
    return LenientAnalysisThreshold(
        code=code,
        label=label,
        grace_days=0,
        ratio=0.0,
        window_days=0,
        priority=0,
        partition="",
        created_at=0,
        cost=0.0,
        ceiling=0.0,
        status=LenientAnalysisThresholdStatus.CREATED,
    )


class LenientAnalysisThresholdRule(Protocol):
    """A rule a lenient analysis threshold must pass. Check returns its problems, or none."""

    def check(self, item: LenientAnalysisThreshold) -> list[str]: ...


@dataclass
class LenientAnalysisThresholdPartitionLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisThreshold) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisThresholdLabelLengthRule:
    max_length: int

    def check(self, item: LenientAnalysisThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAnalysisThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LenientAnalysisThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientAnalysisThresholdRequiredCodeRule:
    message: str

    def check(self, item: LenientAnalysisThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAnalysisThresholdValidator:
    """Runs every rule of a lenient analysis threshold."""

    rules: list[LenientAnalysisThresholdRule]

    def validate(self, item: LenientAnalysisThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientAnalysisThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAnalysisThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_analysis_threshold_validator() -> LenientAnalysisThresholdValidator:
    return LenientAnalysisThresholdValidator(
        rules=[LenientAnalysisThresholdPartitionLengthRule(max_length=86400), LenientAnalysisThresholdLabelLengthRule(max_length=120), LenientAnalysisThresholdCodePrefixRule(prefix="Q"), LenientAnalysisThresholdRequiredCodeRule(message="lenient analysis threshold needs this field")],
    )


class LenientAnalysisThresholdFactor(Protocol):
    """One step of the lenient analysis threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAnalysisThreshold, value: float) -> float: ...


@dataclass
class FlaggedLenientAnalysisThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAnalysisThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientAnalysisThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAnalysisThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientAnalysisThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAnalysisThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientAnalysisThresholdCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: LenientAnalysisThreshold, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class LenientAnalysisThresholdEngine:
    """Runs the lenient analysis threshold steps in order and keeps a trace of each."""

    steps: list[LenientAnalysisThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientAnalysisThreshold) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[LenientAnalysisThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_analysis_threshold_engine(flags: Registry) -> LenientAnalysisThresholdEngine:
    return LenientAnalysisThresholdEngine(
        steps=[FlaggedLenientAnalysisThresholdAdjuster(flags=flags, flag="lenient-analysis-threshold-capped", percent=8.4), PercentLenientAnalysisThresholdAdjuster(percent=2.2), CapLenientAnalysisThresholdAdjuster(cap=42633.0), LenientAnalysisThresholdCeilingOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=4.9,
        ceiling=32106.3,
    )


@dataclass
class LenientAnalysisThresholdView:
    """How screens and exports show a lenient analysis threshold."""

    code: str
    label: str
    grace_days_text: str
    ratio_text: str
    window_days: str
    priority_text: str
    partition: str
    created_at_text: str
    cost_text: str
    ceiling: str
    status_label: str


def to_lenient_analysis_threshold_view(item: LenientAnalysisThreshold) -> LenientAnalysisThresholdView:
    return LenientAnalysisThresholdView(
        code=item.code,
        label=truncate(item.label, 80),
        grace_days_text=str(item.grace_days),
        ratio_text=format(item.ratio, ".2f"),
        window_days=str(item.window_days),
        priority_text=str(item.priority),
        partition=item.partition,
        created_at_text=str(item.created_at),
        cost_text=format(item.cost, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_analysis_threshold_views(
    items: list[LenientAnalysisThreshold],
) -> list[LenientAnalysisThresholdView]:
    views: list[LenientAnalysisThresholdView] = []
    for item in items:
        views.append(to_lenient_analysis_threshold_view(item))
    return views


def sum_lenient_analysis_threshold_view(view: LenientAnalysisThresholdView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_ratio = float(view.ratio_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_grace_days) + parsed_ratio + float(parsed_window_days)


@dataclass
class LenientAnalysisThresholdReport:
    """Totals of lenient analysis thresholds by label."""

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


def build_lenient_analysis_threshold_report(
    title: str,
    items: list[LenientAnalysisThreshold],
    clock: Clock,
) -> LenientAnalysisThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientAnalysisThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_analysis_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74311.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74311.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_analysis_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_estimates_for_threshold(items: list[ExperimentEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_analysis_thresholds_from_estimate(
    items: list[ExperimentEstimate],
) -> list[LenientAnalysisThreshold]:
    out: list[LenientAnalysisThreshold] = []
    for item in items:
        derived = new_lenient_analysis_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_lenient_analysis_threshold(item: LenientAnalysisThreshold) -> str:
    return primary_experiment_notice_bucket(item.projected_load())
