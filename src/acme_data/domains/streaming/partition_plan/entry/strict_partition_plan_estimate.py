"""Strict partition plan estimates: the record, its validation rules, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.variance.schema_notice import classify_schema_notice
from acme_data.domains.streaming.schema.variance.schema_variance import SchemaVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictPartitionPlanEstimateStatus(StrEnum):
    """Where a strict partition plan estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictPartitionPlanEstimate:
    """A strict partition plan estimate as the partition plan team keeps it."""

    code: str
    label: str
    reviewer: str
    discount: float
    weight: float
    rate: float
    amount: float
    sample_rate: float
    batch_size: int
    summary: str
    status: StrictPartitionPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPartitionPlanEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictPartitionPlanEstimateStatus) -> bool:
        match self.status:
            case StrictPartitionPlanEstimateStatus.NEW:
                return next_ == StrictPartitionPlanEstimateStatus.QUEUED or next_ == StrictPartitionPlanEstimateStatus.RUNNING
            case StrictPartitionPlanEstimateStatus.QUEUED:
                return next_ == StrictPartitionPlanEstimateStatus.DONE
            case StrictPartitionPlanEstimateStatus.RUNNING:
                return next_ == StrictPartitionPlanEstimateStatus.DONE
            case StrictPartitionPlanEstimateStatus.DONE:
                return next_ == StrictPartitionPlanEstimateStatus.FAILED
        return False

    def move_to(self, next_: StrictPartitionPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict partition plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(self.sample_rate - float(self.batch_size), 2)

    def copy(self) -> StrictPartitionPlanEstimate:
        return StrictPartitionPlanEstimate(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            discount=self.discount,
            weight=self.weight,
            rate=self.rate,
            amount=self.amount,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_partition_plan_estimate(code: str, label: str) -> StrictPartitionPlanEstimate:
    """Starts a strict partition plan estimate in status new."""
    return StrictPartitionPlanEstimate(
        code=code,
        label=label,
        reviewer="",
        discount=0.0,
        weight=0.0,
        rate=0.0,
        amount=0.0,
        sample_rate=0.0,
        batch_size=0,
        summary="",
        status=StrictPartitionPlanEstimateStatus.NEW,
    )


class StrictPartitionPlanEstimateRule(Protocol):
    """A rule a strict partition plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]: ...


@dataclass
class StrictPartitionPlanEstimateRequiredLabelRule:
    message: str

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPartitionPlanEstimateAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is below minimum"]
        return []


@dataclass
class StrictPartitionPlanEstimateLabelLengthRule:
    max_length: int

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPartitionPlanEstimateCodePrefixRule:
    prefix: str

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictPartitionPlanEstimateRequiredReviewerRule:
    message: str

    def check(self, item: StrictPartitionPlanEstimate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPartitionPlanEstimateValidator:
    """Runs every rule of a strict partition plan estimate."""

    rules: list[StrictPartitionPlanEstimateRule]

    def validate(self, item: StrictPartitionPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictPartitionPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictPartitionPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_partition_plan_estimate_validator() -> StrictPartitionPlanEstimateValidator:
    return StrictPartitionPlanEstimateValidator(
        rules=[StrictPartitionPlanEstimateRequiredLabelRule(message="strict partition plan estimate needs a value"), StrictPartitionPlanEstimateAllowedReviewerRule(allowed=["weighted", "scheduled"]), StrictPartitionPlanEstimateLabelLengthRule(max_length=255), StrictPartitionPlanEstimateCodePrefixRule(prefix="Q"), StrictPartitionPlanEstimateRequiredReviewerRule(message="strict partition plan estimate needs a value")],
    )


class StrictPartitionPlanEstimateAdjuster(Protocol):
    """One step of the strict partition plan estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictPartitionPlanEstimate, value: float) -> float: ...


@dataclass
class MinimumStrictPartitionPlanEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictPartitionPlanEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictPartitionPlanEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictPartitionPlanEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictPartitionPlanEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictPartitionPlanEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictPartitionPlanEstimateEngine:
    """Runs the strict partition plan estimate steps in order and keeps a trace of each."""

    steps: list[StrictPartitionPlanEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictPartitionPlanEstimate) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictPartitionPlanEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_partition_plan_estimate_engine(flags: Registry) -> StrictPartitionPlanEstimateEngine:
    return StrictPartitionPlanEstimateEngine(
        steps=[MinimumStrictPartitionPlanEstimateAdjuster(minimum=13.2), FlaggedStrictPartitionPlanEstimateAdjuster(flags=flags, flag="strict-partition-plan-estimate-strict", percent=-8.2), CapStrictPartitionPlanEstimateAdjuster(cap=27264.0)],
        trace=[],
        floor=3.7,
        ceiling=5408.9,
    )


@dataclass
class StrictPartitionPlanEstimateReport:
    """Totals of strict partition plan estimates by label."""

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


def build_strict_partition_plan_estimate_report(
    title: str,
    items: list[StrictPartitionPlanEstimate],
    clock: Clock,
) -> StrictPartitionPlanEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictPartitionPlanEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_partition_plan_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def strict_partition_plan_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_schema_variances_for_estimate(items: list[SchemaVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_strict_partition_plan_estimates_from_variance(
    items: list[SchemaVariance],
) -> list[StrictPartitionPlanEstimate]:
    out: list[StrictPartitionPlanEstimate] = []
    for item in items:
        derived = new_strict_partition_plan_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_strict_partition_plan_estimate(item: StrictPartitionPlanEstimate) -> str:
    return classify_schema_notice(item.net_total())
