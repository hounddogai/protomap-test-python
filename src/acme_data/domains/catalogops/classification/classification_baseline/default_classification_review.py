"""Default classification reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultClassificationReviewStatus(StrEnum):
    """Where a default classification review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultClassificationReview:
    """The record of a default classification review and its current status."""

    code: str
    name: str
    expires_at: int
    visible: bool
    ceiling: float
    accuracy: float
    status: DefaultClassificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationReviewStatus) -> bool:
        match self.status:
            case DefaultClassificationReviewStatus.CREATED:
                return next_ == DefaultClassificationReviewStatus.VALIDATED or next_ == DefaultClassificationReviewStatus.PUBLISHED
            case DefaultClassificationReviewStatus.VALIDATED:
                match next_:
                    case DefaultClassificationReviewStatus.PUBLISHED | DefaultClassificationReviewStatus.RETIRED:
                        return True
                return False
            case DefaultClassificationReviewStatus.PUBLISHED:
                return next_ == DefaultClassificationReviewStatus.RETIRED
        return False

    def move_to(self, next_: DefaultClassificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(self.accuracy + float(self.expires_at), 2)

    def copy(self) -> DefaultClassificationReview:
        return DefaultClassificationReview(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            visible=self.visible,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_classification_review(code: str, name: str) -> DefaultClassificationReview:
    """Starts a default classification review in status created."""
    return DefaultClassificationReview(
        code=code,
        name=name,
        expires_at=0,
        visible=False,
        ceiling=0.0,
        accuracy=0.0,
        status=DefaultClassificationReviewStatus.CREATED,
    )


class DefaultClassificationReviewRule(Protocol):
    """A rule a default classification review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationReview) -> list[str]: ...


@dataclass
class DefaultClassificationReviewRequiredNameRule:
    message: str

    def check(self, item: DefaultClassificationReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationReview) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class DefaultClassificationReviewCodeLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationReviewValidator:
    """Runs every rule of a default classification review."""

    rules: list[DefaultClassificationReviewRule]

    def validate(self, item: DefaultClassificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultClassificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_review_validator() -> DefaultClassificationReviewValidator:
    return DefaultClassificationReviewValidator(
        rules=[DefaultClassificationReviewRequiredNameRule(message="default classification review needs a value"), DefaultClassificationReviewCeilingRangeRule(min=7.5, max=1982.6), DefaultClassificationReviewCodeLengthRule(max_length=1000)],
    )


class DefaultClassificationReviewAdjuster(Protocol):
    """One step of the default classification review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationReview, value: float) -> float: ...


@dataclass
class CapDefaultClassificationReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultClassificationReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultClassificationReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultClassificationReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultClassificationReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDefaultClassificationReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultClassificationReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultClassificationReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultClassificationReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultClassificationReviewEngine:
    """Runs the default classification review steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultClassificationReview) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultClassificationReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_classification_review_engine(flags: Registry) -> DefaultClassificationReviewEngine:
    return DefaultClassificationReviewEngine(
        steps=[CapDefaultClassificationReviewAdjuster(cap=15103.0), PercentDefaultClassificationReviewAdjuster(percent=13.4), RoundingDefaultClassificationReviewAdjuster(step=5.0), NameDefaultClassificationReviewAdjuster(factors={"online": 1.28, "north": 1.24}), FlaggedDefaultClassificationReviewAdjuster(flags=flags, flag="default-classification-review-primary", percent=-9.5)],
        trace=[],
        floor=2.3,
        ceiling=9725.1,
    )


@dataclass
class DefaultClassificationReviewView:
    """How screens and exports show a default classification review."""

    code: str
    name: str
    expires_at_text: str
    visible: str
    ceiling_text: str
    accuracy_text: str
    status_label: str


def to_default_classification_review_view(item: DefaultClassificationReview) -> DefaultClassificationReviewView:
    return DefaultClassificationReviewView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 120),
        expires_at_text=str(item.expires_at),
        visible=f"{item.visible}",
        ceiling_text=format(item.ceiling, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_review_views(
    items: list[DefaultClassificationReview],
) -> list[DefaultClassificationReviewView]:
    views: list[DefaultClassificationReviewView] = []
    for item in items:
        views.append(to_default_classification_review_view(item))
    return views


def sum_default_classification_review_view(view: DefaultClassificationReviewView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_expires_at) + parsed_ceiling + parsed_accuracy


def default_classification_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_classification_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_classification_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49215.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49215.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_classification_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
