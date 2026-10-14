"""Default dead letter plans: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.quota.global_schema_quota import normalize_global_schema_quota_code
from acme_data.domains.streaming.schema.quota.schema_reservation import SchemaReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultDeadLetterPlanStatus(StrEnum):
    """Where a default dead letter plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultDeadLetterPlan:
    """A default dead letter plan as the dead letter team keeps it."""

    code: str
    label: str
    region: str
    capacity: int
    updated_at: int
    score: float
    ratio: float
    floor_value: float
    status: DefaultDeadLetterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultDeadLetterPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultDeadLetterPlanStatus) -> bool:
        match self.status:
            case DefaultDeadLetterPlanStatus.PLANNED:
                match next_:
                    case DefaultDeadLetterPlanStatus.IN_PROGRESS | DefaultDeadLetterPlanStatus.COMPLETED:
                        return True
                return False
            case DefaultDeadLetterPlanStatus.SCHEDULED:
                return next_ == DefaultDeadLetterPlanStatus.COMPLETED or next_ == DefaultDeadLetterPlanStatus.CANCELLED
            case DefaultDeadLetterPlanStatus.IN_PROGRESS:
                match next_:
                    case DefaultDeadLetterPlanStatus.COMPLETED | DefaultDeadLetterPlanStatus.CANCELLED:
                        return True
                return False
            case DefaultDeadLetterPlanStatus.COMPLETED:
                return next_ == DefaultDeadLetterPlanStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultDeadLetterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default dead letter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.score + self.ratio, 2)

    def copy(self) -> DefaultDeadLetterPlan:
        return DefaultDeadLetterPlan(
            code=self.code,
            label=self.label,
            region=self.region,
            capacity=self.capacity,
            updated_at=self.updated_at,
            score=self.score,
            ratio=self.ratio,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_dead_letter_plan(code: str, label: str) -> DefaultDeadLetterPlan:
    """Starts a default dead letter plan in status planned."""
    return DefaultDeadLetterPlan(
        code=code,
        label=label,
        region="",
        capacity=0,
        updated_at=0,
        score=0.0,
        ratio=0.0,
        floor_value=0.0,
        status=DefaultDeadLetterPlanStatus.PLANNED,
    )


class DefaultDeadLetterPlanRule(Protocol):
    """A rule a default dead letter plan must pass. Check returns its problems, or none."""

    def check(self, item: DefaultDeadLetterPlan) -> list[str]: ...


@dataclass
class DefaultDeadLetterPlanScoreRangeRule:
    min: float
    max: float

    def check(self, item: DefaultDeadLetterPlan) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultDeadLetterPlanRequiredRegionRule:
    message: str

    def check(self, item: DefaultDeadLetterPlan) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultDeadLetterPlanLabelLengthRule:
    max_length: int

    def check(self, item: DefaultDeadLetterPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultDeadLetterPlanValidator:
    """Runs every rule of a default dead letter plan."""

    rules: list[DefaultDeadLetterPlanRule]

    def validate(self, item: DefaultDeadLetterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultDeadLetterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultDeadLetterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_dead_letter_plan_validator() -> DefaultDeadLetterPlanValidator:
    return DefaultDeadLetterPlanValidator(
        rules=[DefaultDeadLetterPlanScoreRangeRule(min=9.0, max=2115.3), DefaultDeadLetterPlanRequiredRegionRule(message="default dead letter plan needs a value"), DefaultDeadLetterPlanLabelLengthRule(max_length=255)],
    )


class DefaultDeadLetterPlanModifier(Protocol):
    """One step of the default dead letter plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float: ...


@dataclass
class MinimumDefaultDeadLetterPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultDeadLetterPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultDeadLetterPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultDeadLetterPlanFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentDefaultDeadLetterPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultDeadLetterPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultDeadLetterPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultDeadLetterPlanEngine:
    """Runs the default dead letter plan steps in order and keeps a trace of each."""

    steps: list[DefaultDeadLetterPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultDeadLetterPlan) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DefaultDeadLetterPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_dead_letter_plan_engine(flags: Registry) -> DefaultDeadLetterPlanEngine:
    return DefaultDeadLetterPlanEngine(
        steps=[MinimumDefaultDeadLetterPlanAdjuster(minimum=48.7), RoundingDefaultDeadLetterPlanAdjuster(step=0.5), FlaggedDefaultDeadLetterPlanAdjuster(flags=flags, flag="default-dead-letter-plan-batched", percent=-7.2), DefaultDeadLetterPlanFloorValueOffsetAdjuster(weight=1.5), PercentDefaultDeadLetterPlanAdjuster(percent=-12.5), TieredDefaultDeadLetterPlanAdjuster(bounds=[218.0, 3895.0, 7218.0], rates=[1.1, 1.03, 1.01])],
        trace=[],
        floor=4.7,
        ceiling=35654.5,
    )


@dataclass
class DefaultDeadLetterPlanReport:
    """Totals of default dead letter plans by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_dead_letter_plan_report(
    title: str,
    items: list[DefaultDeadLetterPlan],
    clock: Clock,
) -> DefaultDeadLetterPlanReport:
    groups: dict[str, list[DefaultDeadLetterPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultDeadLetterPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return DefaultDeadLetterPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_dead_letter_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_dead_letter_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92280.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92280.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_default_dead_letter_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_dead_letter_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_schema_reservations_for_plan(items: list[SchemaReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_default_dead_letter_plans_from_reservation(
    items: list[SchemaReservation],
) -> list[DefaultDeadLetterPlan]:
    out: list[DefaultDeadLetterPlan] = []
    for item in items:
        derived = new_default_dead_letter_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_default_dead_letter_plan(item: DefaultDeadLetterPlan) -> str:
    return normalize_global_schema_quota_code(item.code)
