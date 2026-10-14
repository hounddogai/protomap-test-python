"""Adaptive check run reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveCheckRunReviewStatus(StrEnum):
    """Where a adaptive check run review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveCheckRunReview:
    """A adaptive check run review as the check run team keeps it."""

    code: str
    name: str
    ceiling: float
    amount: float
    created_at: int
    country: str
    status: AdaptiveCheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCheckRunReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCheckRunReviewStatus) -> bool:
        match self.status:
            case AdaptiveCheckRunReviewStatus.DRAFT:
                match next_:
                    case AdaptiveCheckRunReviewStatus.ACTIVE:
                        return True
                return False
            case AdaptiveCheckRunReviewStatus.PENDING:
                return next_ == AdaptiveCheckRunReviewStatus.SUSPENDED or next_ == AdaptiveCheckRunReviewStatus.CLOSED
            case AdaptiveCheckRunReviewStatus.ACTIVE:
                return next_ == AdaptiveCheckRunReviewStatus.SUSPENDED
            case AdaptiveCheckRunReviewStatus.SUSPENDED:
                return next_ == AdaptiveCheckRunReviewStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveCheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive check run review'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.created_at) - self.ceiling, 2)

    def copy(self) -> AdaptiveCheckRunReview:
        return AdaptiveCheckRunReview(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            amount=self.amount,
            created_at=self.created_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_check_run_review(code: str, name: str) -> AdaptiveCheckRunReview:
    """Starts a adaptive check run review in status draft."""
    return AdaptiveCheckRunReview(
        code=code,
        name=name,
        ceiling=0.0,
        amount=0.0,
        created_at=0,
        country="",
        status=AdaptiveCheckRunReviewStatus.DRAFT,
    )


class AdaptiveCheckRunReviewRule(Protocol):
    """A rule a adaptive check run review must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCheckRunReview) -> list[str]: ...


@dataclass
class AdaptiveCheckRunReviewRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveCheckRunReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunReviewAmountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCheckRunReview) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCheckRunReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveCheckRunReview) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveCheckRunReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveCheckRunReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class AdaptiveCheckRunReviewCountryLengthRule:
    max_length: int

    def check(self, item: AdaptiveCheckRunReview) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCheckRunReviewValidator:
    """Runs every rule of a adaptive check run review."""

    rules: list[AdaptiveCheckRunReviewRule]

    def validate(self, item: AdaptiveCheckRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCheckRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCheckRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_check_run_review_validator() -> AdaptiveCheckRunReviewValidator:
    return AdaptiveCheckRunReviewValidator(
        rules=[AdaptiveCheckRunReviewRequiredCodeRule(message="adaptive check run review needs this field"), AdaptiveCheckRunReviewAmountRangeRule(min=4.1, max=3585.4), AdaptiveCheckRunReviewCeilingRangeRule(min=6.7, max=3042.9), AdaptiveCheckRunReviewAllowedCodeRule(allowed=["legacy"]), AdaptiveCheckRunReviewCountryLengthRule(max_length=64)],
    )


class AdaptiveCheckRunReviewStep(Protocol):
    """One step of the adaptive check run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float: ...


@dataclass
class CapAdaptiveCheckRunReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveCheckRunReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveCheckRunReviewCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RoundingAdaptiveCheckRunReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveCheckRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveCheckRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveCheckRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveCheckRunReviewEngine:
    """Runs the adaptive check run review steps in order and keeps a trace of each."""

    steps: list[AdaptiveCheckRunReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveCheckRunReview) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[AdaptiveCheckRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_check_run_review_engine() -> AdaptiveCheckRunReviewEngine:
    return AdaptiveCheckRunReviewEngine(
        steps=[CapAdaptiveCheckRunReviewAdjuster(cap=34823.0), MinimumAdaptiveCheckRunReviewAdjuster(minimum=49.5), AdaptiveCheckRunReviewCeilingOffsetAdjuster(weight=1.48), RoundingAdaptiveCheckRunReviewAdjuster(step=0.5), TieredAdaptiveCheckRunReviewAdjuster(bounds=[2035.0, 4724.0, 9210.0], rates=[1.14, 0.89, 0.83]), PercentAdaptiveCheckRunReviewAdjuster(percent=5.3)],
        trace=[],
        floor=3.3,
        ceiling=56006.3,
    )


@dataclass
class AdaptiveCheckRunReviewView:
    """How screens and exports show a adaptive check run review."""

    code_text: str
    name: str
    ceiling: str
    amount: str
    created_at: str
    country_text: str
    status_label: str


def to_adaptive_check_run_review_view(item: AdaptiveCheckRunReview) -> AdaptiveCheckRunReviewView:
    return AdaptiveCheckRunReviewView(
        code_text=item.code,
        name=truncate(item.name, 120),
        ceiling=format(item.ceiling, ".2f"),
        amount=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        country_text=truncate(item.country, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_check_run_review_views(items: list[AdaptiveCheckRunReview]) -> list[AdaptiveCheckRunReviewView]:
    views: list[AdaptiveCheckRunReviewView] = []
    for item in items:
        views.append(to_adaptive_check_run_review_view(item))
    return views


def sum_adaptive_check_run_review_view(view: AdaptiveCheckRunReviewView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount)
    parsed_created_at = int(view.created_at)
    return parsed_ceiling + parsed_amount + float(parsed_created_at)


def adaptive_check_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37344.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37344.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_check_run_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
