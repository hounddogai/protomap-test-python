"""Manual dimension mappings: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDimensionMappingStatus(StrEnum):
    """Where a manual dimension mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualDimensionMapping:
    """One manual dimension mapping, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    budget: float
    maximum: float
    pinned: bool
    grace_days: int
    column: str
    status: ManualDimensionMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDimensionMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualDimensionMappingStatus) -> bool:
        match self.status:
            case ManualDimensionMappingStatus.PROPOSED:
                return next_ == ManualDimensionMappingStatus.REJECTED
            case ManualDimensionMappingStatus.APPROVED:
                match next_:
                    case ManualDimensionMappingStatus.REJECTED:
                        return True
                return False
            case ManualDimensionMappingStatus.REJECTED:
                match next_:
                    case ManualDimensionMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDimensionMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dimension mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.maximum - float(self.grace_days), 2)

    def copy(self) -> ManualDimensionMapping:
        return ManualDimensionMapping(
            code=self.code,
            title=self.title,
            segment=self.segment,
            budget=self.budget,
            maximum=self.maximum,
            pinned=self.pinned,
            grace_days=self.grace_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_dimension_mapping(code: str, title: str) -> ManualDimensionMapping:
    """Starts a manual dimension mapping in status proposed."""
    return ManualDimensionMapping(
        code=code,
        title=title,
        segment="",
        budget=0.0,
        maximum=0.0,
        pinned=False,
        grace_days=0,
        column="",
        status=ManualDimensionMappingStatus.PROPOSED,
    )


class ManualDimensionMappingRule(Protocol):
    """A rule a manual dimension mapping must pass. Check returns its problems, or none."""

    def check(self, item: ManualDimensionMapping) -> list[str]: ...


@dataclass
class ManualDimensionMappingRequiredCodeRule:
    message: str

    def check(self, item: ManualDimensionMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDimensionMappingCodeLengthRule:
    max_length: int

    def check(self, item: ManualDimensionMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionMappingRequiredTitleRule:
    message: str

    def check(self, item: ManualDimensionMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualDimensionMappingColumnLengthRule:
    max_length: int

    def check(self, item: ManualDimensionMapping) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionMappingSegmentLengthRule:
    max_length: int

    def check(self, item: ManualDimensionMapping) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDimensionMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ManualDimensionMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDimensionMappingValidator:
    """Runs every rule of a manual dimension mapping."""

    rules: list[ManualDimensionMappingRule]

    def validate(self, item: ManualDimensionMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDimensionMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDimensionMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_dimension_mapping_validator() -> ManualDimensionMappingValidator:
    return ManualDimensionMappingValidator(
        rules=[ManualDimensionMappingRequiredCodeRule(message="manual dimension mapping needs this field"), ManualDimensionMappingCodeLengthRule(max_length=80), ManualDimensionMappingRequiredTitleRule(message="manual dimension mapping needs this field"), ManualDimensionMappingColumnLengthRule(max_length=3600), ManualDimensionMappingSegmentLengthRule(max_length=80), ManualDimensionMappingBudgetRangeRule(min=9.1, max=4721.8)],
    )


class ManualDimensionMappingStep(Protocol):
    """One step of the manual dimension mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDimensionMapping, value: float) -> float: ...


@dataclass
class MinimumManualDimensionMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDimensionMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualDimensionMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDimensionMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentManualDimensionMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualDimensionMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualDimensionMappingEngine:
    """Runs the manual dimension mapping steps in order and keeps a trace of each."""

    steps: list[ManualDimensionMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualDimensionMapping) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ManualDimensionMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_dimension_mapping_engine() -> ManualDimensionMappingEngine:
    return ManualDimensionMappingEngine(
        steps=[MinimumManualDimensionMappingAdjuster(minimum=34.3), RoundingManualDimensionMappingAdjuster(step=0.05), SegmentManualDimensionMappingAdjuster(factors={"central": 1.33})],
        trace=[],
        floor=1.1,
        ceiling=27740.1,
    )


@dataclass
class ManualDimensionMappingView:
    """How screens and exports show a manual dimension mapping."""

    code_text: str
    title: str
    segment_text: str
    budget: str
    maximum: str
    pinned: str
    grace_days_text: str
    column: str
    status_label: str


def to_manual_dimension_mapping_view(item: ManualDimensionMapping) -> ManualDimensionMappingView:
    return ManualDimensionMappingView(
        code_text=item.code,
        title=item.title,
        segment_text=item.segment,
        budget=format(item.budget, ".2f"),
        maximum=format(item.maximum, ".2f"),
        pinned=f"{item.pinned}",
        grace_days_text=str(item.grace_days),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_manual_dimension_mapping_views(items: list[ManualDimensionMapping]) -> list[ManualDimensionMappingView]:
    views: list[ManualDimensionMappingView] = []
    for item in items:
        views.append(to_manual_dimension_mapping_view(item))
    return views


def sum_manual_dimension_mapping_view(view: ManualDimensionMappingView) -> float:
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_budget + parsed_maximum + float(parsed_grace_days)


@dataclass
class ManualDimensionMappingReport:
    """Totals of manual dimension mappings by segment."""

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


def build_manual_dimension_mapping_report(
    title: str,
    items: list[ManualDimensionMapping],
    clock: Clock,
) -> ManualDimensionMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualDimensionMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_dimension_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_dimension_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23578.0:
            break
        spent += amount
        accepted += 1
    return accepted
