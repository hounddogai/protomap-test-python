"""Legacy cell run plans: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_proposal.batched_cell_run_proposal import (
    batched_cell_run_proposal_weight,
)
from acme_data.domains.notebooks.cell_run.run_proposal.cell_run_metric import CellRunMetric
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCellRunPlanStatus(StrEnum):
    """Where a legacy cell run plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyCellRunPlan:
    """A legacy cell run plan as the cell run team keeps it."""

    code: str
    name: str
    threshold: float
    row_count: int
    drift: float
    ratio: float
    status: LegacyCellRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunPlanStatus) -> bool:
        match self.status:
            case LegacyCellRunPlanStatus.CREATED:
                return next_ == LegacyCellRunPlanStatus.PUBLISHED or next_ == LegacyCellRunPlanStatus.RETIRED
            case LegacyCellRunPlanStatus.VALIDATED:
                return next_ == LegacyCellRunPlanStatus.PUBLISHED or next_ == LegacyCellRunPlanStatus.RETIRED
            case LegacyCellRunPlanStatus.PUBLISHED:
                match next_:
                    case LegacyCellRunPlanStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCellRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.ratio + float(self.row_count), 2)

    def copy(self) -> LegacyCellRunPlan:
        return LegacyCellRunPlan(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            row_count=self.row_count,
            drift=self.drift,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_cell_run_plan(code: str, name: str) -> LegacyCellRunPlan:
    """Starts a legacy cell run plan in status created."""
    return LegacyCellRunPlan(
        code=code,
        name=name,
        threshold=0.0,
        row_count=0,
        drift=0.0,
        ratio=0.0,
        status=LegacyCellRunPlanStatus.CREATED,
    )


class LegacyCellRunPlanRule(Protocol):
    """A rule a legacy cell run plan must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunPlan) -> list[str]: ...


@dataclass
class LegacyCellRunPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunPlanRequiredNameRule:
    message: str

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunPlanCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCellRunPlanRatioRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCellRunPlanNameLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunPlanCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunPlanValidator:
    """Runs every rule of a legacy cell run plan."""

    rules: list[LegacyCellRunPlanRule]

    def validate(self, item: LegacyCellRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCellRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_plan_validator() -> LegacyCellRunPlanValidator:
    return LegacyCellRunPlanValidator(
        rules=[LegacyCellRunPlanDriftRangeRule(min=0.3, max=4365.4), LegacyCellRunPlanRequiredNameRule(message="legacy cell run plan needs an entry"), LegacyCellRunPlanCodePrefixRule(prefix="ACM"), LegacyCellRunPlanRatioRangeRule(min=0.6, max=2440.3), LegacyCellRunPlanNameLengthRule(max_length=16), LegacyCellRunPlanCodeLengthRule(max_length=1000)],
    )


class LegacyCellRunPlanModifier(Protocol):
    """One step of the legacy cell run plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float: ...


@dataclass
class PercentLegacyCellRunPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLegacyCellRunPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLegacyCellRunPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyCellRunPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyCellRunPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyCellRunPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyCellRunPlanEngine:
    """Runs the legacy cell run plan steps in order and keeps a trace of each."""

    steps: list[LegacyCellRunPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyCellRunPlan) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyCellRunPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_cell_run_plan_engine() -> LegacyCellRunPlanEngine:
    return LegacyCellRunPlanEngine(
        steps=[PercentLegacyCellRunPlanAdjuster(percent=-0.1), NameLegacyCellRunPlanAdjuster(factors={"retail": 0.89, "east": 1.25, "online": 0.84}), CapLegacyCellRunPlanAdjuster(cap=5625.0), TieredLegacyCellRunPlanAdjuster(bounds=[554.0, 3207.0, 4654.0, 5609.0], rates=[1.01, 0.82, 0.94, 1.19]), MinimumLegacyCellRunPlanAdjuster(minimum=11.6)],
        trace=[],
        floor=4.6,
        ceiling=42884.8,
    )


@dataclass
class LegacyCellRunPlanReport:
    """Totals of legacy cell run plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_cell_run_plan_report(
    title: str,
    items: list[LegacyCellRunPlan],
    clock: Clock,
) -> LegacyCellRunPlanReport:
    groups: dict[str, list[LegacyCellRunPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCellRunPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LegacyCellRunPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_cell_run_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_cell_run_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_legacy_cell_run_plan(score: float) -> str:
    """Names the band a legacy cell run plan score falls in."""
    if score < 16.9:
        return "medium"
    if score < 46.8:
        return "watch"
    if score < 95.0:
        return "high"
    return "ok"


def legacy_cell_run_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52469.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52469.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_cell_run_metrics_for_plan(items: list[CellRunMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_legacy_cell_run_plans_from_metric(items: list[CellRunMetric]) -> list[LegacyCellRunPlan]:
    out: list[LegacyCellRunPlan] = []
    for item in items:
        derived = new_legacy_cell_run_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_legacy_cell_run_plan(item: LegacyCellRunPlan) -> float:
    return batched_cell_run_proposal_weight(8, True)
