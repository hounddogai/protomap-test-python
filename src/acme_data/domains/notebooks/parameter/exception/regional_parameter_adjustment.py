"""Regional parameter adjustments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalParameterAdjustmentStatus(StrEnum):
    """Where a regional parameter adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalParameterAdjustment:
    """A regional parameter adjustment as the parameter team keeps it."""

    code: str
    name: str
    reviewer: str
    accuracy: float
    ratio: float
    external_ref: str
    status: RegionalParameterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterAdjustmentStatus) -> bool:
        match self.status:
            case RegionalParameterAdjustmentStatus.PLANNED:
                return next_ == RegionalParameterAdjustmentStatus.COMPLETED
            case RegionalParameterAdjustmentStatus.SCHEDULED:
                match next_:
                    case RegionalParameterAdjustmentStatus.COMPLETED:
                        return True
                return False
            case RegionalParameterAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case RegionalParameterAdjustmentStatus.COMPLETED | RegionalParameterAdjustmentStatus.CANCELLED:
                        return True
                return False
            case RegionalParameterAdjustmentStatus.COMPLETED:
                return next_ == RegionalParameterAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalParameterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(self.ratio - self.accuracy, 2)

    def copy(self) -> RegionalParameterAdjustment:
        return RegionalParameterAdjustment(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            ratio=self.ratio,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_parameter_adjustment(code: str, name: str) -> RegionalParameterAdjustment:
    """Starts a regional parameter adjustment in status planned."""
    return RegionalParameterAdjustment(
        code=code,
        name=name,
        reviewer="",
        accuracy=0.0,
        ratio=0.0,
        external_ref="",
        status=RegionalParameterAdjustmentStatus.PLANNED,
    )


class RegionalParameterAdjustmentRule(Protocol):
    """A rule a regional parameter adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterAdjustment) -> list[str]: ...


@dataclass
class RegionalParameterAdjustmentRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterAdjustmentReviewerLengthRule:
    max_length: int

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterAdjustmentAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: RegionalParameterAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is too long"]
        return []


@dataclass
class RegionalParameterAdjustmentValidator:
    """Runs every rule of a regional parameter adjustment."""

    rules: list[RegionalParameterAdjustmentRule]

    def validate(self, item: RegionalParameterAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_adjustment_validator() -> RegionalParameterAdjustmentValidator:
    return RegionalParameterAdjustmentValidator(
        rules=[RegionalParameterAdjustmentRequiredExternalRefRule(message="regional parameter adjustment needs this field"), RegionalParameterAdjustmentCodeLengthRule(max_length=80), RegionalParameterAdjustmentNameLengthRule(max_length=120), RegionalParameterAdjustmentReviewerLengthRule(max_length=120), RegionalParameterAdjustmentRequiredCodeRule(message="regional parameter adjustment needs a value"), RegionalParameterAdjustmentAllowedReviewerRule(allowed=["pending", "weighted"])],
    )


class RegionalParameterAdjustmentFactor(Protocol):
    """One step of the regional parameter adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float: ...


@dataclass
class MinimumRegionalParameterAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalParameterAdjustmentRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class NameRegionalParameterAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalParameterAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalParameterAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalParameterAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalParameterAdjustmentEngine:
    """Runs the regional parameter adjustment steps in order and keeps a trace of each."""

    steps: list[RegionalParameterAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalParameterAdjustment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalParameterAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_parameter_adjustment_engine(flags: Registry) -> RegionalParameterAdjustmentEngine:
    return RegionalParameterAdjustmentEngine(
        steps=[MinimumRegionalParameterAdjustmentAdjuster(minimum=32.5), RegionalParameterAdjustmentRatioOffsetAdjuster(weight=1.52), NameRegionalParameterAdjustmentAdjuster(factors={"central": 0.75, "south": 0.75, "retail": 1.04}), FlaggedRegionalParameterAdjustmentAdjuster(flags=flags, flag="regional-parameter-adjustment-scheduled", percent=5.1), PercentRegionalParameterAdjustmentAdjuster(percent=-5.9)],
        trace=[],
        floor=3.4,
        ceiling=96610.5,
    )


@dataclass
class RegionalParameterAdjustmentView:
    """How screens and exports show a regional parameter adjustment."""

    code: str
    name: str
    reviewer: str
    accuracy_text: str
    ratio_text: str
    external_ref: str
    status_label: str


def to_regional_parameter_adjustment_view(item: RegionalParameterAdjustment) -> RegionalParameterAdjustmentView:
    return RegionalParameterAdjustmentView(
        code=truncate(item.code, 80),
        name=item.name,
        reviewer=truncate(item.reviewer, 64),
        accuracy_text=format(item.accuracy, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_regional_parameter_adjustment_views(
    items: list[RegionalParameterAdjustment],
) -> list[RegionalParameterAdjustmentView]:
    views: list[RegionalParameterAdjustmentView] = []
    for item in items:
        views.append(to_regional_parameter_adjustment_view(item))
    return views


def sum_regional_parameter_adjustment_view(view: RegionalParameterAdjustmentView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_ratio = float(view.ratio_text)
    return parsed_accuracy + parsed_ratio


@dataclass
class RegionalParameterAdjustmentReport:
    """Totals of regional parameter adjustments by name."""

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


def build_regional_parameter_adjustment_report(
    title: str,
    items: list[RegionalParameterAdjustment],
    clock: Clock,
) -> RegionalParameterAdjustmentReport:
    groups: dict[str, list[RegionalParameterAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalParameterAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalParameterAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_parameter_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_parameter_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def regional_parameter_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
