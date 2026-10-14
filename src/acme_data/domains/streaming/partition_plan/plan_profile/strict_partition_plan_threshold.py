"""Strict partition plan thresholds: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictPartitionPlanThresholdStatus(StrEnum):
    """Where a strict partition plan threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictPartitionPlanThreshold:
    """A strict partition plan threshold. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    priority: int
    version: int
    status: StrictPartitionPlanThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPartitionPlanThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictPartitionPlanThresholdStatus) -> bool:
        match self.status:
            case StrictPartitionPlanThresholdStatus.REQUESTED:
                return next_ == StrictPartitionPlanThresholdStatus.EXPIRED
            case StrictPartitionPlanThresholdStatus.GRANTED:
                match next_:
                    case StrictPartitionPlanThresholdStatus.EXPIRED:
                        return True
                return False
            case StrictPartitionPlanThresholdStatus.REVOKED:
                return next_ == StrictPartitionPlanThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: StrictPartitionPlanThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict partition plan threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'strict partition plan threshold'} {self.code}"

    def effective_total(self) -> float:
        return round(self.weight - float(self.priority), 2)

    def copy(self) -> StrictPartitionPlanThreshold:
        return StrictPartitionPlanThreshold(
            code=self.code,
            label=self.label,
            weight=self.weight,
            priority=self.priority,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_partition_plan_threshold(code: str, label: str) -> StrictPartitionPlanThreshold:
    """Starts a strict partition plan threshold in status requested."""
    return StrictPartitionPlanThreshold(
        code=code,
        label=label,
        weight=0.0,
        priority=0,
        version=0,
        status=StrictPartitionPlanThresholdStatus.REQUESTED,
    )


class StrictPartitionPlanThresholdRule(Protocol):
    """A rule a strict partition plan threshold must pass. Check returns its problems, or none."""

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]: ...


@dataclass
class StrictPartitionPlanThresholdCodeLengthRule:
    max_length: int

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPartitionPlanThresholdPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictPartitionPlanThresholdWeightRangeRule:
    min: float
    max: float

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictPartitionPlanThresholdRequiredLabelRule:
    message: str

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictPartitionPlanThresholdLabelLengthRule:
    max_length: int

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictPartitionPlanThresholdCodePrefixRule:
    prefix: str

    def check(self, item: StrictPartitionPlanThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictPartitionPlanThresholdValidator:
    """Runs every rule of a strict partition plan threshold."""

    rules: list[StrictPartitionPlanThresholdRule]

    def validate(self, item: StrictPartitionPlanThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictPartitionPlanThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictPartitionPlanThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_partition_plan_threshold_validator() -> StrictPartitionPlanThresholdValidator:
    return StrictPartitionPlanThresholdValidator(
        rules=[StrictPartitionPlanThresholdCodeLengthRule(max_length=255), StrictPartitionPlanThresholdPriorityRangeRule(min=64, max=120), StrictPartitionPlanThresholdWeightRangeRule(min=4.2, max=2455.2), StrictPartitionPlanThresholdRequiredLabelRule(message="strict partition plan threshold needs this field"), StrictPartitionPlanThresholdLabelLengthRule(max_length=255), StrictPartitionPlanThresholdCodePrefixRule(prefix="OPS")],
    )


class StrictPartitionPlanThresholdAdjuster(Protocol):
    """One step of the strict partition plan threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float: ...


@dataclass
class TieredStrictPartitionPlanThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictPartitionPlanThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictPartitionPlanThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictPartitionPlanThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictPartitionPlanThresholdWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: StrictPartitionPlanThreshold, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class StrictPartitionPlanThresholdEngine:
    """Runs the strict partition plan threshold steps in order and keeps a trace of each."""

    steps: list[StrictPartitionPlanThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictPartitionPlanThreshold) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[StrictPartitionPlanThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_partition_plan_threshold_engine(flags: Registry) -> StrictPartitionPlanThresholdEngine:
    return StrictPartitionPlanThresholdEngine(
        steps=[TieredStrictPartitionPlanThresholdAdjuster(bounds=[109.0, 3666.0, 4205.0, 4470.0], rates=[0.98, 0.86, 0.92, 1.05]), MinimumStrictPartitionPlanThresholdAdjuster(minimum=13.9), FlaggedStrictPartitionPlanThresholdAdjuster(flags=flags, flag="strict-partition-plan-threshold-primary", percent=-2.8), PercentStrictPartitionPlanThresholdAdjuster(percent=-3.7), StrictPartitionPlanThresholdWeightOffsetAdjuster(weight=1.26)],
        trace=[],
        floor=3.9,
        ceiling=54038.2,
    )


@dataclass
class StrictPartitionPlanThresholdReport:
    """Totals of strict partition plan thresholds by label."""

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


def build_strict_partition_plan_threshold_report(
    title: str,
    items: list[StrictPartitionPlanThreshold],
    clock: Clock,
) -> StrictPartitionPlanThresholdReport:
    groups: dict[str, list[StrictPartitionPlanThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictPartitionPlanThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return StrictPartitionPlanThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_partition_plan_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_strict_partition_plan_threshold(score: float) -> str:
    """Names the band a strict partition plan threshold score falls in."""
    if score < 39.8:
        return "minimal"
    if score < 47.8:
        return "critical"
    if score < 75.1:
        return "elevated"
    return "ok"


def strict_partition_plan_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52197.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52197.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_partition_plan_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
