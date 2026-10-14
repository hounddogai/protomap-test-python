"""Weighted purpose targets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class WeightedPurposeTargetStatus(StrEnum):
    """Where a weighted purpose target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedPurposeTarget:
    """A weighted purpose target as the purpose team keeps it."""

    code: str
    name: str
    sample_rate: float
    summary: str
    window_days: int
    discount: float
    revision: int
    source: str
    null_ratio: float
    retries: int
    status: WeightedPurposeTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeTargetStatus) -> bool:
        match self.status:
            case WeightedPurposeTargetStatus.OPEN:
                match next_:
                    case WeightedPurposeTargetStatus.IN_REVIEW:
                        return True
                return False
            case WeightedPurposeTargetStatus.IN_REVIEW:
                return next_ == WeightedPurposeTargetStatus.RESOLVED or next_ == WeightedPurposeTargetStatus.REOPENED
            case WeightedPurposeTargetStatus.RESOLVED:
                return next_ == WeightedPurposeTargetStatus.REOPENED or next_ == WeightedPurposeTargetStatus.ARCHIVED
            case WeightedPurposeTargetStatus.REOPENED:
                return next_ == WeightedPurposeTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedPurposeTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'weighted purpose target'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.revision) - self.discount, 2)

    def copy(self) -> WeightedPurposeTarget:
        return WeightedPurposeTarget(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            summary=self.summary,
            window_days=self.window_days,
            discount=self.discount,
            revision=self.revision,
            source=self.source,
            null_ratio=self.null_ratio,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_purpose_target(code: str, name: str) -> WeightedPurposeTarget:
    """Starts a weighted purpose target in status open."""
    return WeightedPurposeTarget(
        code=code,
        name=name,
        sample_rate=0.0,
        summary="",
        window_days=0,
        discount=0.0,
        revision=0,
        source="",
        null_ratio=0.0,
        retries=0,
        status=WeightedPurposeTargetStatus.OPEN,
    )


class WeightedPurposeTargetRule(Protocol):
    """A rule a weighted purpose target must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPurposeTarget) -> list[str]: ...


@dataclass
class WeightedPurposeTargetRequiredSummaryRule:
    message: str

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeTargetSourceLengthRule:
    max_length: int

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPurposeTargetWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedPurposeTargetSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedPurposeTargetCodeLengthRule:
    max_length: int

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPurposeTargetRequiredNameRule:
    message: str

    def check(self, item: WeightedPurposeTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeTargetValidator:
    """Runs every rule of a weighted purpose target."""

    rules: list[WeightedPurposeTargetRule]

    def validate(self, item: WeightedPurposeTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedPurposeTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPurposeTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_purpose_target_validator() -> WeightedPurposeTargetValidator:
    return WeightedPurposeTargetValidator(
        rules=[WeightedPurposeTargetRequiredSummaryRule(message="weighted purpose target needs a value"), WeightedPurposeTargetSourceLengthRule(max_length=32), WeightedPurposeTargetWindowDaysRangeRule(min=255, max=1000), WeightedPurposeTargetSampleRateRangeRule(min=7.9, max=1534.5), WeightedPurposeTargetCodeLengthRule(max_length=86400), WeightedPurposeTargetRequiredNameRule(message="weighted purpose target needs this field")],
    )


class WeightedPurposeTargetAdjuster(Protocol):
    """One step of the weighted purpose target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedPurposeTarget, value: float) -> float: ...


@dataclass
class CapWeightedPurposeTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedPurposeTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedPurposeTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedPurposeTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceWeightedPurposeTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedPurposeTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedPurposeTargetEngine:
    """Runs the weighted purpose target steps in order and keeps a trace of each."""

    steps: list[WeightedPurposeTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedPurposeTarget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedPurposeTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_purpose_target_engine() -> WeightedPurposeTargetEngine:
    return WeightedPurposeTargetEngine(
        steps=[CapWeightedPurposeTargetAdjuster(cap=17527.0), MinimumWeightedPurposeTargetAdjuster(minimum=30.5), SourceWeightedPurposeTargetAdjuster(factors={"central": 1.39, "online": 1.35, "south": 0.7})],
        trace=[],
        floor=1.1,
        ceiling=31902.6,
    )


@dataclass
class WeightedPurposeTargetView:
    """How screens and exports show a weighted purpose target."""

    code: str
    name_text: str
    sample_rate: str
    summary: str
    window_days_text: str
    discount: str
    revision_text: str
    source: str
    null_ratio: str
    retries_text: str
    status_label: str


def to_weighted_purpose_target_view(item: WeightedPurposeTarget) -> WeightedPurposeTargetView:
    return WeightedPurposeTargetView(
        code=item.code,
        name_text=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        summary=item.summary,
        window_days_text=str(item.window_days),
        discount=format(item.discount, ".2f"),
        revision_text=str(item.revision),
        source=item.source,
        null_ratio=format(item.null_ratio, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_purpose_target_views(items: list[WeightedPurposeTarget]) -> list[WeightedPurposeTargetView]:
    views: list[WeightedPurposeTargetView] = []
    for item in items:
        views.append(to_weighted_purpose_target_view(item))
    return views


def sum_weighted_purpose_target_view(view: WeightedPurposeTargetView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_window_days = int(view.window_days_text)
    parsed_discount = float(view.discount)
    return parsed_sample_rate + float(parsed_window_days) + parsed_discount


def weighted_purpose_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_weighted_purpose_target_code(code: str) -> str:
    """Puts a weighted purpose target code in its canonical WPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPT-"):
        return clean
    return f"WPT-{clean.replace(' ', '-')}"
