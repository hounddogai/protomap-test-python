"""Classification segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ClassificationSegmentStatus(StrEnum):
    """Where a classification segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationSegment:
    """A classification segment as the classification team keeps it."""

    code: str
    title: str
    category: str
    minimum: float
    discount: float
    floor_value: float
    owner_team: str
    freshness_hours: int
    duration_minutes: int
    status: ClassificationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationSegmentStatus) -> bool:
        match self.status:
            case ClassificationSegmentStatus.OPEN:
                return next_ == ClassificationSegmentStatus.RESOLVED or next_ == ClassificationSegmentStatus.REOPENED
            case ClassificationSegmentStatus.IN_REVIEW:
                match next_:
                    case ClassificationSegmentStatus.ARCHIVED:
                        return True
                return False
            case ClassificationSegmentStatus.RESOLVED:
                match next_:
                    case ClassificationSegmentStatus.REOPENED | ClassificationSegmentStatus.ARCHIVED:
                        return True
                return False
            case ClassificationSegmentStatus.REOPENED:
                return next_ == ClassificationSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ClassificationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.freshness_hours) - self.floor_value, 2)

    def copy(self) -> ClassificationSegment:
        return ClassificationSegment(
            code=self.code,
            title=self.title,
            category=self.category,
            minimum=self.minimum,
            discount=self.discount,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_classification_segment(code: str, title: str) -> ClassificationSegment:
    """Starts a classification segment in status open."""
    return ClassificationSegment(
        code=code,
        title=title,
        category="",
        minimum=0.0,
        discount=0.0,
        floor_value=0.0,
        owner_team="",
        freshness_hours=0,
        duration_minutes=0,
        status=ClassificationSegmentStatus.OPEN,
    )


class ClassificationSegmentRule(Protocol):
    """A rule a classification segment must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationSegment) -> list[str]: ...


@dataclass
class ClassificationSegmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationSegment) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ClassificationSegmentRequiredCategoryRule:
    message: str

    def check(self, item: ClassificationSegment) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationSegmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: ClassificationSegment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationSegmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ClassificationSegment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationSegmentValidator:
    """Runs every rule of a classification segment."""

    rules: list[ClassificationSegmentRule]

    def validate(self, item: ClassificationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_segment_validator() -> ClassificationSegmentValidator:
    return ClassificationSegmentValidator(
        rules=[ClassificationSegmentMinimumRangeRule(min=6.0, max=3629.3), ClassificationSegmentRequiredCategoryRule(message="classification segment needs this field"), ClassificationSegmentRequiredOwnerTeamRule(message="classification segment needs a value"), ClassificationSegmentOwnerTeamLengthRule(max_length=120)],
    )


class ClassificationSegmentStep(Protocol):
    """One step of the classification segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationSegment, value: float) -> float: ...


@dataclass
class MinimumClassificationSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryClassificationSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ClassificationSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredClassificationSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedClassificationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingClassificationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ClassificationSegmentEngine:
    """Runs the classification segment steps in order and keeps a trace of each."""

    steps: list[ClassificationSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationSegment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_segment_engine(flags: Registry) -> ClassificationSegmentEngine:
    return ClassificationSegmentEngine(
        steps=[MinimumClassificationSegmentAdjuster(minimum=39.4), CategoryClassificationSegmentAdjuster(factors={"online": 1.1, "retail": 1.19, "north": 0.9}), TieredClassificationSegmentAdjuster(bounds=[2771.0, 5434.0, 9335.0, 9718.0], rates=[0.96, 1.11, 1.0, 1.2]), FlaggedClassificationSegmentAdjuster(flags=flags, flag="classification-segment-global", percent=-9.3), RoundingClassificationSegmentAdjuster(step=1.0)],
        trace=[],
        floor=2.6,
        ceiling=67747.5,
    )


@dataclass
class ClassificationSegmentView:
    """How screens and exports show a classification segment."""

    code: str
    title_text: str
    category: str
    minimum: str
    discount: str
    floor_value: str
    owner_team_text: str
    freshness_hours: str
    duration_minutes: str
    status_label: str


def to_classification_segment_view(item: ClassificationSegment) -> ClassificationSegmentView:
    return ClassificationSegmentView(
        code=item.code,
        title_text=item.title,
        category=item.category,
        minimum=format(item.minimum, ".2f"),
        discount=format(item.discount, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        owner_team_text=item.owner_team,
        freshness_hours=str(item.freshness_hours),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_classification_segment_views(items: list[ClassificationSegment]) -> list[ClassificationSegmentView]:
    views: list[ClassificationSegmentView] = []
    for item in items:
        views.append(to_classification_segment_view(item))
    return views


def sum_classification_segment_view(view: ClassificationSegmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    parsed_floor_value = float(view.floor_value)
    return parsed_minimum + parsed_discount + parsed_floor_value


def classification_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59984.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_classification_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_classification_segment(score: float) -> str:
    """Names the band a classification segment score falls in."""
    if score < 3.7:
        return "high"
    if score < 8.9:
        return "watch"
    if score < 82.2:
        return "ok"
    return "critical"


def classification_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
