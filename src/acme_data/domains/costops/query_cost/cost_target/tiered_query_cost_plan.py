"""Tiered query cost plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredQueryCostPlanStatus(StrEnum):
    """Where a tiered query cost plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredQueryCostPlan:
    """A tiered query cost plan. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    budget: float
    source: str
    accuracy: float
    revision: int
    score: float
    description: str
    schema_version: int
    status: TieredQueryCostPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryCostPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryCostPlanStatus) -> bool:
        match self.status:
            case TieredQueryCostPlanStatus.CREATED:
                return next_ == TieredQueryCostPlanStatus.RETIRED
            case TieredQueryCostPlanStatus.VALIDATED:
                return next_ == TieredQueryCostPlanStatus.RETIRED
            case TieredQueryCostPlanStatus.PUBLISHED:
                match next_:
                    case TieredQueryCostPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredQueryCostPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query cost plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(self.score + float(self.revision), 2)

    def copy(self) -> TieredQueryCostPlan:
        return TieredQueryCostPlan(
            code=self.code,
            name=self.name,
            approved=self.approved,
            budget=self.budget,
            source=self.source,
            accuracy=self.accuracy,
            revision=self.revision,
            score=self.score,
            description=self.description,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_query_cost_plan(code: str, name: str) -> TieredQueryCostPlan:
    """Starts a tiered query cost plan in status created."""
    return TieredQueryCostPlan(
        code=code,
        name=name,
        approved=False,
        budget=0.0,
        source="",
        accuracy=0.0,
        revision=0,
        score=0.0,
        description="",
        schema_version=0,
        status=TieredQueryCostPlanStatus.CREATED,
    )


class TieredQueryCostPlanRule(Protocol):
    """A rule a tiered query cost plan must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryCostPlan) -> list[str]: ...


@dataclass
class TieredQueryCostPlanBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TieredQueryCostPlan) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredQueryCostPlanNameLengthRule:
    max_length: int

    def check(self, item: TieredQueryCostPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredQueryCostPlanRequiredSourceRule:
    message: str

    def check(self, item: TieredQueryCostPlan) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryCostPlanRequiredDescriptionRule:
    message: str

    def check(self, item: TieredQueryCostPlan) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryCostPlanValidator:
    """Runs every rule of a tiered query cost plan."""

    rules: list[TieredQueryCostPlanRule]

    def validate(self, item: TieredQueryCostPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredQueryCostPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryCostPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_cost_plan_validator() -> TieredQueryCostPlanValidator:
    return TieredQueryCostPlanValidator(
        rules=[TieredQueryCostPlanBudgetRangeRule(min=4.8, max=3383.1), TieredQueryCostPlanNameLengthRule(max_length=64), TieredQueryCostPlanRequiredSourceRule(message="tiered query cost plan needs an entry"), TieredQueryCostPlanRequiredDescriptionRule(message="tiered query cost plan needs a value")],
    )


class TieredQueryCostPlanFactor(Protocol):
    """One step of the tiered query cost plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float: ...


@dataclass
class PercentTieredQueryCostPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredQueryCostPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredQueryCostPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredQueryCostPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceTieredQueryCostPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredQueryCostPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryCostPlanEngine:
    """Runs the tiered query cost plan steps in order and keeps a trace of each."""

    steps: list[TieredQueryCostPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredQueryCostPlan) -> float:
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

    def evaluate_all(self, items: list[TieredQueryCostPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_query_cost_plan_engine() -> TieredQueryCostPlanEngine:
    return TieredQueryCostPlanEngine(
        steps=[PercentTieredQueryCostPlanAdjuster(percent=16.6), RoundingTieredQueryCostPlanAdjuster(step=1.0), TieredTieredQueryCostPlanAdjuster(bounds=[342.0, 1322.0, 7777.0], rates=[0.84, 1.03, 0.92]), CapTieredQueryCostPlanAdjuster(cap=44539.0), SourceTieredQueryCostPlanAdjuster(factors={"north": 0.87})],
        trace=[],
        floor=3.1,
        ceiling=53869.8,
    )


@dataclass
class TieredQueryCostPlanView:
    """How screens and exports show a tiered query cost plan."""

    code: str
    name: str
    approved: str
    budget: str
    source_text: str
    accuracy: str
    revision: str
    score: str
    description: str
    schema_version_text: str
    status_label: str


def to_tiered_query_cost_plan_view(item: TieredQueryCostPlan) -> TieredQueryCostPlanView:
    return TieredQueryCostPlanView(
        code=item.code,
        name=item.name,
        approved=f"{item.approved}",
        budget=format(item.budget, ".2f"),
        source_text=truncate(item.source, 120),
        accuracy=format(item.accuracy, ".2f"),
        revision=str(item.revision),
        score=format(item.score, ".2f"),
        description=item.description,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_cost_plan_views(items: list[TieredQueryCostPlan]) -> list[TieredQueryCostPlanView]:
    views: list[TieredQueryCostPlanView] = []
    for item in items:
        views.append(to_tiered_query_cost_plan_view(item))
    return views


def sum_tiered_query_cost_plan_view(view: TieredQueryCostPlanView) -> float:
    parsed_budget = float(view.budget)
    parsed_accuracy = float(view.accuracy)
    parsed_revision = int(view.revision)
    return parsed_budget + parsed_accuracy + float(parsed_revision)


@dataclass
class TieredQueryCostPlanReport:
    """Totals of tiered query cost plans by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_query_cost_plan_report(
    title: str,
    items: list[TieredQueryCostPlan],
    clock: Clock,
) -> TieredQueryCostPlanReport:
    groups: dict[str, list[TieredQueryCostPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredQueryCostPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return TieredQueryCostPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_query_cost_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_query_cost_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_query_cost_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_tiered_query_cost_plan_code(code: str) -> str:
    """Puts a tiered query cost plan code in its canonical TQCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQCP-"):
        return clean
    return f"TQCP-{clean.replace(' ', '-')}"
