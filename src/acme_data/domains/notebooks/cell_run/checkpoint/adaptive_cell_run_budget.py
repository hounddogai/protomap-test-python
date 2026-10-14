"""Adaptive cell run budgets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveCellRunBudgetStatus(StrEnum):
    """Where a adaptive cell run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveCellRunBudget:
    """The record of a adaptive cell run budget and its current status."""

    code: str
    label: str
    segment: str
    row_count: int
    expires_at: int
    ratio: float
    status: AdaptiveCellRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCellRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCellRunBudgetStatus) -> bool:
        match self.status:
            case AdaptiveCellRunBudgetStatus.PROPOSED:
                return next_ == AdaptiveCellRunBudgetStatus.APPROVED
            case AdaptiveCellRunBudgetStatus.APPROVED:
                return next_ == AdaptiveCellRunBudgetStatus.REJECTED or next_ == AdaptiveCellRunBudgetStatus.WITHDRAWN
            case AdaptiveCellRunBudgetStatus.REJECTED:
                match next_:
                    case AdaptiveCellRunBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCellRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive cell run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive cell run budget'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.ratio - float(self.row_count), 2)

    def copy(self) -> AdaptiveCellRunBudget:
        return AdaptiveCellRunBudget(
            code=self.code,
            label=self.label,
            segment=self.segment,
            row_count=self.row_count,
            expires_at=self.expires_at,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_cell_run_budget(code: str, label: str) -> AdaptiveCellRunBudget:
    """Starts a adaptive cell run budget in status proposed."""
    return AdaptiveCellRunBudget(
        code=code,
        label=label,
        segment="",
        row_count=0,
        expires_at=0,
        ratio=0.0,
        status=AdaptiveCellRunBudgetStatus.PROPOSED,
    )


class AdaptiveCellRunBudgetRule(Protocol):
    """A rule a adaptive cell run budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCellRunBudget) -> list[str]: ...


@dataclass
class AdaptiveCellRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCellRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCellRunBudgetLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveCellRunBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCellRunBudgetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCellRunBudget) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCellRunBudgetCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveCellRunBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveCellRunBudgetValidator:
    """Runs every rule of a adaptive cell run budget."""

    rules: list[AdaptiveCellRunBudgetRule]

    def validate(self, item: AdaptiveCellRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveCellRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCellRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_cell_run_budget_validator() -> AdaptiveCellRunBudgetValidator:
    return AdaptiveCellRunBudgetValidator(
        rules=[AdaptiveCellRunBudgetRequiredCodeRule(message="adaptive cell run budget needs an entry"), AdaptiveCellRunBudgetLabelLengthRule(max_length=255), AdaptiveCellRunBudgetRowCountRangeRule(min=64, max=255), AdaptiveCellRunBudgetCodePrefixRule(prefix="Q")],
    )


class AdaptiveCellRunBudgetAdjuster(Protocol):
    """One step of the adaptive cell run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveCellRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentAdaptiveCellRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveCellRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveCellRunBudgetRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class TieredAdaptiveCellRunBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveCellRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCellRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveCellRunBudgetEngine:
    """Runs the adaptive cell run budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveCellRunBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveCellRunBudget) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveCellRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_cell_run_budget_engine(flags: Registry) -> AdaptiveCellRunBudgetEngine:
    return AdaptiveCellRunBudgetEngine(
        steps=[FlaggedAdaptiveCellRunBudgetAdjuster(flags=flags, flag="adaptive-cell-run-budget-global", percent=-2.2), SegmentAdaptiveCellRunBudgetAdjuster(factors={"retail": 1.38, "south": 1.07}), MinimumAdaptiveCellRunBudgetAdjuster(minimum=47.1), AdaptiveCellRunBudgetRatioOffsetAdjuster(weight=1.65), TieredAdaptiveCellRunBudgetAdjuster(bounds=[2002.0, 2240.0, 3898.0], rates=[0.91, 0.89, 1.19]), CapAdaptiveCellRunBudgetAdjuster(cap=15248.0)],
        trace=[],
        floor=3.8,
        ceiling=78198.4,
    )


@dataclass
class AdaptiveCellRunBudgetView:
    """How screens and exports show a adaptive cell run budget."""

    code_text: str
    label: str
    segment_text: str
    row_count: str
    expires_at: str
    ratio: str
    status_label: str


def to_adaptive_cell_run_budget_view(item: AdaptiveCellRunBudget) -> AdaptiveCellRunBudgetView:
    return AdaptiveCellRunBudgetView(
        code_text=item.code,
        label=truncate(item.label, 64),
        segment_text=truncate(item.segment, 120),
        row_count=str(item.row_count),
        expires_at=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_cell_run_budget_views(items: list[AdaptiveCellRunBudget]) -> list[AdaptiveCellRunBudgetView]:
    views: list[AdaptiveCellRunBudgetView] = []
    for item in items:
        views.append(to_adaptive_cell_run_budget_view(item))
    return views


def sum_adaptive_cell_run_budget_view(view: AdaptiveCellRunBudgetView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_expires_at = int(view.expires_at)
    parsed_ratio = float(view.ratio)
    return float(parsed_row_count) + float(parsed_expires_at) + parsed_ratio


def adaptive_cell_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_adaptive_cell_run_budget(score: float) -> str:
    """Names the band a adaptive cell run budget score falls in."""
    if score < 33.2:
        return "minimal"
    if score < 58.3:
        return "elevated"
    return "low"


def adaptive_cell_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_cell_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
