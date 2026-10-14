"""Legacy budget thresholds: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.tier.pending_idle_cluster_tier import (
    PendingIdleClusterTier,
    pending_idle_cluster_tier_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyBudgetThresholdStatus(StrEnum):
    """Where a legacy budget threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyBudgetThreshold:
    """The record of a legacy budget threshold and its current status."""

    code: str
    title: str
    active: bool
    floor_value: float
    drift: float
    feature_name: str
    status: LegacyBudgetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetThresholdStatus) -> bool:
        match self.status:
            case LegacyBudgetThresholdStatus.PLANNED:
                return next_ == LegacyBudgetThresholdStatus.SCHEDULED or next_ == LegacyBudgetThresholdStatus.COMPLETED
            case LegacyBudgetThresholdStatus.SCHEDULED:
                return next_ == LegacyBudgetThresholdStatus.COMPLETED or next_ == LegacyBudgetThresholdStatus.CANCELLED
            case LegacyBudgetThresholdStatus.IN_PROGRESS:
                return next_ == LegacyBudgetThresholdStatus.COMPLETED or next_ == LegacyBudgetThresholdStatus.CANCELLED
            case LegacyBudgetThresholdStatus.COMPLETED:
                match next_:
                    case LegacyBudgetThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBudgetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(self.floor_value - self.drift, 2)

    def copy(self) -> LegacyBudgetThreshold:
        return LegacyBudgetThreshold(
            code=self.code,
            title=self.title,
            active=self.active,
            floor_value=self.floor_value,
            drift=self.drift,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_budget_threshold(code: str, title: str) -> LegacyBudgetThreshold:
    """Starts a legacy budget threshold in status planned."""
    return LegacyBudgetThreshold(
        code=code,
        title=title,
        active=False,
        floor_value=0.0,
        drift=0.0,
        feature_name="",
        status=LegacyBudgetThresholdStatus.PLANNED,
    )


class LegacyBudgetThresholdRule(Protocol):
    """A rule a legacy budget threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetThreshold) -> list[str]: ...


@dataclass
class LegacyBudgetThresholdAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is out of range"]
        return []


@dataclass
class LegacyBudgetThresholdFeatureNameLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetThresholdDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyBudgetThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyBudgetThresholdRequiredCodeRule:
    message: str

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetThresholdTitleLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetThresholdValidator:
    """Runs every rule of a legacy budget threshold."""

    rules: list[LegacyBudgetThresholdRule]

    def validate(self, item: LegacyBudgetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyBudgetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_threshold_validator() -> LegacyBudgetThresholdValidator:
    return LegacyBudgetThresholdValidator(
        rules=[LegacyBudgetThresholdAllowedFeatureNameRule(allowed=[]), LegacyBudgetThresholdFeatureNameLengthRule(max_length=16), LegacyBudgetThresholdDriftRangeRule(min=1.9, max=4070.8), LegacyBudgetThresholdCodePrefixRule(prefix="X"), LegacyBudgetThresholdRequiredCodeRule(message="legacy budget threshold needs a value"), LegacyBudgetThresholdTitleLengthRule(max_length=32)],
    )


class LegacyBudgetThresholdModifier(Protocol):
    """One step of the legacy budget threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyBudgetThreshold, value: float) -> float: ...


@dataclass
class LegacyBudgetThresholdFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LegacyBudgetThreshold, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class MinimumLegacyBudgetThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyBudgetThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyBudgetThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyBudgetThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyBudgetThresholdEngine:
    """Runs the legacy budget threshold steps in order and keeps a trace of each."""

    steps: list[LegacyBudgetThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyBudgetThreshold) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[LegacyBudgetThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_budget_threshold_engine() -> LegacyBudgetThresholdEngine:
    return LegacyBudgetThresholdEngine(
        steps=[LegacyBudgetThresholdFloorValueOffsetAdjuster(weight=0.62), MinimumLegacyBudgetThresholdAdjuster(minimum=6.7), RoundingLegacyBudgetThresholdAdjuster(step=0.05)],
        trace=[],
        floor=1.9,
        ceiling=60144.2,
    )


@dataclass
class LegacyBudgetThresholdReport:
    """Totals of legacy budget thresholds by title."""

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


def build_legacy_budget_threshold_report(
    title: str,
    items: list[LegacyBudgetThreshold],
    clock: Clock,
) -> LegacyBudgetThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyBudgetThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_budget_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_budget_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_budget_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-budget-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_idle_cluster_tiers_for_threshold(items: list[PendingIdleClusterTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_budget_thresholds_from_tier(items: list[PendingIdleClusterTier]) -> list[LegacyBudgetThreshold]:
    out: list[LegacyBudgetThreshold] = []
    for item in items:
        derived = new_legacy_budget_threshold(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_legacy_budget_threshold(item: LegacyBudgetThreshold) -> str:
    return pending_idle_cluster_tier_bucket(item.projected_total())
