"""Measure reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasureReviewStatus(StrEnum):
    """Where a measure review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MeasureReview:
    """The record of a measure review and its current status."""

    code: str
    label: str
    sequence: int
    name: str
    feature_name: str
    discount: float
    capacity: int
    weight: float
    status: MeasureReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureReviewStatus) -> bool:
        match self.status:
            case MeasureReviewStatus.CREATED:
                match next_:
                    case MeasureReviewStatus.VALIDATED | MeasureReviewStatus.RETIRED:
                        return True
                return False
            case MeasureReviewStatus.VALIDATED:
                return next_ == MeasureReviewStatus.PUBLISHED or next_ == MeasureReviewStatus.RETIRED
            case MeasureReviewStatus.PUBLISHED:
                match next_:
                    case MeasureReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'measure review'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.discount * float(self.capacity), 2)

    def copy(self) -> MeasureReview:
        return MeasureReview(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            name=self.name,
            feature_name=self.feature_name,
            discount=self.discount,
            capacity=self.capacity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_review(code: str, label: str) -> MeasureReview:
    """Starts a measure review in status created."""
    return MeasureReview(
        code=code,
        label=label,
        sequence=0,
        name="",
        feature_name="",
        discount=0.0,
        capacity=0,
        weight=0.0,
        status=MeasureReviewStatus.CREATED,
    )


class MeasureReviewRule(Protocol):
    """A rule a measure review must pass. Check returns its problems, or none."""

    def check(self, item: MeasureReview) -> list[str]: ...


@dataclass
class MeasureReviewFeatureNameLengthRule:
    max_length: int

    def check(self, item: MeasureReview) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureReviewAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: MeasureReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is above maximum"]
        return []


@dataclass
class MeasureReviewRequiredNameRule:
    message: str

    def check(self, item: MeasureReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureReviewCapacityRangeRule:
    min: int
    max: int

    def check(self, item: MeasureReview) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class MeasureReviewValidator:
    """Runs every rule of a measure review."""

    rules: list[MeasureReviewRule]

    def validate(self, item: MeasureReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_review_validator() -> MeasureReviewValidator:
    return MeasureReviewValidator(
        rules=[MeasureReviewFeatureNameLengthRule(max_length=255), MeasureReviewAllowedFeatureNameRule(allowed=["legacy"]), MeasureReviewRequiredNameRule(message="measure review needs an entry"), MeasureReviewCapacityRangeRule(min=32, max=86400)],
    )


class MeasureReviewFactor(Protocol):
    """One step of the measure review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureReview, value: float) -> float: ...


@dataclass
class FlaggedMeasureReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureReviewDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: MeasureReview, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingMeasureReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelMeasureReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: MeasureReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MeasureReviewEngine:
    """Runs the measure review steps in order and keeps a trace of each."""

    steps: list[MeasureReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureReview) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[MeasureReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_review_engine(flags: Registry) -> MeasureReviewEngine:
    return MeasureReviewEngine(
        steps=[FlaggedMeasureReviewAdjuster(flags=flags, flag="measure-review-primary", percent=-9.6), MeasureReviewDiscountOffsetAdjuster(weight=0.8), RoundingMeasureReviewAdjuster(step=1.0), LabelMeasureReviewAdjuster(factors={"south": 0.72, "retail": 0.79})],
        trace=[],
        floor=3.7,
        ceiling=72649.4,
    )


@dataclass
class MeasureReviewView:
    """How screens and exports show a measure review."""

    code: str
    label_text: str
    sequence: str
    name: str
    feature_name: str
    discount: str
    capacity_text: str
    weight: str
    status_label: str


def to_measure_review_view(item: MeasureReview) -> MeasureReviewView:
    return MeasureReviewView(
        code=item.code,
        label_text=item.label,
        sequence=str(item.sequence),
        name=item.name,
        feature_name=item.feature_name,
        discount=format(item.discount, ".2f"),
        capacity_text=str(item.capacity),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_review_views(items: list[MeasureReview]) -> list[MeasureReviewView]:
    views: list[MeasureReviewView] = []
    for item in items:
        views.append(to_measure_review_view(item))
    return views


def sum_measure_review_view(view: MeasureReviewView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_discount = float(view.discount)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_sequence) + parsed_discount + float(parsed_capacity)


def measure_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18125.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18125.0:
            break
        spent += amount
        accepted += 1
    return accepted


def measure_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_measure_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_measure_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
