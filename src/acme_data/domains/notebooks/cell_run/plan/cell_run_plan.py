"""Cell run plans: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunPlanStatus(StrEnum):
    """Where a cell run plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunPlan:
    """One cell run plan, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    visible: bool
    segment: str
    status: CellRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunPlanStatus) -> bool:
        match self.status:
            case CellRunPlanStatus.OPEN:
                return next_ == CellRunPlanStatus.RESOLVED or next_ == CellRunPlanStatus.ARCHIVED
            case CellRunPlanStatus.IN_REVIEW:
                match next_:
                    case CellRunPlanStatus.REOPENED | CellRunPlanStatus.ARCHIVED:
                        return True
                return False
            case CellRunPlanStatus.RESOLVED:
                match next_:
                    case CellRunPlanStatus.REOPENED:
                        return True
                return False
            case CellRunPlanStatus.REOPENED:
                return next_ == CellRunPlanStatus.ARCHIVED
        return False

    def move_to(self, next_: CellRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> CellRunPlan:
        return CellRunPlan(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            visible=self.visible,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cell_run_plan(code: str, label: str) -> CellRunPlan:
    """Starts a cell run plan in status open."""
    return CellRunPlan(
        code=code,
        label=label,
        sample_rate=0.0,
        visible=False,
        segment="",
        status=CellRunPlanStatus.OPEN,
    )


class CellRunPlanRule(Protocol):
    """A rule a cell run plan must pass. Check returns its problems, or none."""

    def check(self, item: CellRunPlan) -> list[str]: ...


@dataclass
class CellRunPlanVisibleGuardRule:
    limit: float

    def check(self, item: CellRunPlan) -> list[str]:
        if item.visible and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class CellRunPlanSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CellRunPlan) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunPlanRequiredSegmentRule:
    message: str

    def check(self, item: CellRunPlan) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunPlanLabelLengthRule:
    max_length: int

    def check(self, item: CellRunPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CellRunPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class CellRunPlanCodePrefixRule:
    prefix: str

    def check(self, item: CellRunPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunPlanValidator:
    """Runs every rule of a cell run plan."""

    rules: list[CellRunPlanRule]

    def validate(self, item: CellRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_plan_validator() -> CellRunPlanValidator:
    return CellRunPlanValidator(
        rules=[CellRunPlanVisibleGuardRule(limit=0.5), CellRunPlanSampleRateRangeRule(min=3.5, max=3276.6), CellRunPlanRequiredSegmentRule(message="cell run plan needs this field"), CellRunPlanLabelLengthRule(max_length=16), CellRunPlanAllowedLabelRule(allowed=[]), CellRunPlanCodePrefixRule(prefix="OPS")],
    )


class CellRunPlanFactor(Protocol):
    """One step of the cell run plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunPlan, value: float) -> float: ...


@dataclass
class CapCellRunPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCellRunPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CellRunPlanSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumCellRunPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentCellRunPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCellRunPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunPlanEngine:
    """Runs the cell run plan steps in order and keeps a trace of each."""

    steps: list[CellRunPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunPlan) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_plan_engine() -> CellRunPlanEngine:
    return CellRunPlanEngine(
        steps=[CapCellRunPlanAdjuster(cap=14707.0), TieredCellRunPlanAdjuster(bounds=[2318.0, 6141.0, 7561.0, 8650.0], rates=[0.99, 1.01, 0.92, 0.96]), CellRunPlanSampleRateOffsetAdjuster(weight=0.86), MinimumCellRunPlanAdjuster(minimum=28.0), SegmentCellRunPlanAdjuster(factors={"north": 0.94, "online": 1.1}), PercentCellRunPlanAdjuster(percent=-1.6)],
        trace=[],
        floor=1.1,
        ceiling=87220.8,
    )


@dataclass
class CellRunPlanView:
    """How screens and exports show a cell run plan."""

    code: str
    label: str
    sample_rate: str
    visible: str
    segment_text: str
    status_label: str


def to_cell_run_plan_view(item: CellRunPlan) -> CellRunPlanView:
    return CellRunPlanView(
        code=item.code,
        label=item.label,
        sample_rate=format(item.sample_rate, ".2f"),
        visible=f"{item.visible}",
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_plan_views(items: list[CellRunPlan]) -> list[CellRunPlanView]:
    views: list[CellRunPlanView] = []
    for item in items:
        views.append(to_cell_run_plan_view(item))
    return views


def sum_cell_run_plan_view(view: CellRunPlanView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    return parsed_sample_rate


@dataclass
class CellRunPlanReport:
    """Totals of cell run plans by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_cell_run_plan_report(title: str, items: list[CellRunPlan], clock: Clock) -> CellRunPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CellRunPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cell_run_plan(score: float) -> str:
    """Names the band a cell run plan score falls in."""
    if score < 20.3:
        return "ok"
    if score < 66.8:
        return "low"
    return "critical"
