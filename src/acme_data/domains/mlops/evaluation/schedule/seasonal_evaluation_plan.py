"""Seasonal evaluation plans: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.tiered_shadow_plan.tiered_shadow_slot import (
    TieredShadowSlot,
    normalize_tiered_shadow_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalEvaluationPlanStatus(StrEnum):
    """Where a seasonal evaluation plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalEvaluationPlan:
    """A seasonal evaluation plan. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    column: str
    attributes: dict[str, str]
    batch_size: int
    minimum: float
    grace_days: int
    region: str
    status: SeasonalEvaluationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalEvaluationPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalEvaluationPlanStatus) -> bool:
        match self.status:
            case SeasonalEvaluationPlanStatus.OPEN:
                match next_:
                    case SeasonalEvaluationPlanStatus.IN_REVIEW | SeasonalEvaluationPlanStatus.RESOLVED:
                        return True
                return False
            case SeasonalEvaluationPlanStatus.IN_REVIEW:
                match next_:
                    case SeasonalEvaluationPlanStatus.REOPENED:
                        return True
                return False
            case SeasonalEvaluationPlanStatus.RESOLVED:
                return next_ == SeasonalEvaluationPlanStatus.REOPENED or next_ == SeasonalEvaluationPlanStatus.ARCHIVED
            case SeasonalEvaluationPlanStatus.REOPENED:
                return next_ == SeasonalEvaluationPlanStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalEvaluationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal evaluation plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal evaluation plan'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.grace_days) + self.minimum, 2)

    def copy(self) -> SeasonalEvaluationPlan:
        return SeasonalEvaluationPlan(
            code=self.code,
            name=self.name,
            currency=self.currency,
            column=self.column,
            attributes=self.attributes,
            batch_size=self.batch_size,
            minimum=self.minimum,
            grace_days=self.grace_days,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_evaluation_plan(code: str, name: str) -> SeasonalEvaluationPlan:
    """Starts a seasonal evaluation plan in status open."""
    return SeasonalEvaluationPlan(
        code=code,
        name=name,
        currency="",
        column="",
        attributes={},
        batch_size=0,
        minimum=0.0,
        grace_days=0,
        region="",
        status=SeasonalEvaluationPlanStatus.OPEN,
    )


class SeasonalEvaluationPlanRule(Protocol):
    """A rule a seasonal evaluation plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalEvaluationPlan) -> list[str]: ...


@dataclass
class SeasonalEvaluationPlanRequiredColumnRule:
    message: str

    def check(self, item: SeasonalEvaluationPlan) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalEvaluationPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalEvaluationPlan) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalEvaluationPlanRequiredCurrencyRule:
    message: str

    def check(self, item: SeasonalEvaluationPlan) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalEvaluationPlanMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalEvaluationPlan) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalEvaluationPlanValidator:
    """Runs every rule of a seasonal evaluation plan."""

    rules: list[SeasonalEvaluationPlanRule]

    def validate(self, item: SeasonalEvaluationPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalEvaluationPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalEvaluationPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_evaluation_plan_validator() -> SeasonalEvaluationPlanValidator:
    return SeasonalEvaluationPlanValidator(
        rules=[SeasonalEvaluationPlanRequiredColumnRule(message="seasonal evaluation plan needs this field"), SeasonalEvaluationPlanGraceDaysRangeRule(min=32, max=1000), SeasonalEvaluationPlanRequiredCurrencyRule(message="seasonal evaluation plan needs a value"), SeasonalEvaluationPlanMinimumRangeRule(min=7.0, max=2015.8)],
    )


class SeasonalEvaluationPlanAdjuster(Protocol):
    """One step of the seasonal evaluation plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float: ...


@dataclass
class PercentSeasonalEvaluationPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalEvaluationPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionSeasonalEvaluationPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalEvaluationPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalEvaluationPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalEvaluationPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalEvaluationPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalEvaluationPlanEngine:
    """Runs the seasonal evaluation plan steps in order and keeps a trace of each."""

    steps: list[SeasonalEvaluationPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalEvaluationPlan) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalEvaluationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_evaluation_plan_engine() -> SeasonalEvaluationPlanEngine:
    return SeasonalEvaluationPlanEngine(
        steps=[PercentSeasonalEvaluationPlanAdjuster(percent=-2.3), MinimumSeasonalEvaluationPlanAdjuster(minimum=49.3), RegionSeasonalEvaluationPlanAdjuster(factors={"retail": 1.0, "west": 0.85}), RoundingSeasonalEvaluationPlanAdjuster(step=0.1), CapSeasonalEvaluationPlanAdjuster(cap=30173.0), TieredSeasonalEvaluationPlanAdjuster(bounds=[3284.0, 7508.0, 9286.0], rates=[1.02, 1.17, 1.06])],
        trace=[],
        floor=0.9,
        ceiling=1895.5,
    )


@dataclass
class SeasonalEvaluationPlanView:
    """How screens and exports show a seasonal evaluation plan."""

    code: str
    name_text: str
    currency: str
    column: str
    batch_size_text: str
    minimum_text: str
    grace_days: str
    region: str
    status_label: str


def to_seasonal_evaluation_plan_view(item: SeasonalEvaluationPlan) -> SeasonalEvaluationPlanView:
    return SeasonalEvaluationPlanView(
        code=item.code,
        name_text=item.name,
        currency=item.currency,
        column=truncate(item.column, 80),
        batch_size_text=str(item.batch_size),
        minimum_text=format(item.minimum, ".2f"),
        grace_days=str(item.grace_days),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_evaluation_plan_views(items: list[SeasonalEvaluationPlan]) -> list[SeasonalEvaluationPlanView]:
    views: list[SeasonalEvaluationPlanView] = []
    for item in items:
        views.append(to_seasonal_evaluation_plan_view(item))
    return views


def sum_seasonal_evaluation_plan_view(view: SeasonalEvaluationPlanView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_minimum = float(view.minimum_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_batch_size) + parsed_minimum + float(parsed_grace_days)


@dataclass
class SeasonalEvaluationPlanReport:
    """Totals of seasonal evaluation plans by region."""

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


def build_seasonal_evaluation_plan_report(
    title: str,
    items: list[SeasonalEvaluationPlan],
    clock: Clock,
) -> SeasonalEvaluationPlanReport:
    groups: dict[str, list[SeasonalEvaluationPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalEvaluationPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return SeasonalEvaluationPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_evaluation_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55903.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55903.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_evaluation_plan(score: float) -> str:
    """Names the band a seasonal evaluation plan score falls in."""
    if score < 5.6:
        return "low"
    if score < 60.2:
        return "watch"
    if score < 69.9:
        return "elevated"
    return "minimal"


def seasonal_evaluation_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_evaluation_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_tiered_shadow_slots_for_plan(items: list[TieredShadowSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_evaluation_plans_from_slot(items: list[TieredShadowSlot]) -> list[SeasonalEvaluationPlan]:
    out: list[SeasonalEvaluationPlan] = []
    for item in items:
        derived = new_seasonal_evaluation_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_seasonal_evaluation_plan(item: SeasonalEvaluationPlan) -> str:
    return normalize_tiered_shadow_slot_code(item.code)
