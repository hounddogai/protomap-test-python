"""Dead letter reviews: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.quota.consumer_lag_quota import (
    ConsumerLagQuota,
    consumer_lag_quota_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DeadLetterReviewStatus(StrEnum):
    """Where a dead letter review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeadLetterReview:
    """One dead letter review, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    row_count: int
    capacity: int
    score: float
    country: str
    contact_email: str
    status: DeadLetterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterReviewStatus) -> bool:
        match self.status:
            case DeadLetterReviewStatus.OPEN:
                match next_:
                    case DeadLetterReviewStatus.REOPENED:
                        return True
                return False
            case DeadLetterReviewStatus.IN_REVIEW:
                match next_:
                    case DeadLetterReviewStatus.RESOLVED:
                        return True
                return False
            case DeadLetterReviewStatus.RESOLVED:
                match next_:
                    case DeadLetterReviewStatus.REOPENED | DeadLetterReviewStatus.ARCHIVED:
                        return True
                return False
            case DeadLetterReviewStatus.REOPENED:
                return next_ == DeadLetterReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: DeadLetterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'dead letter review'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) - float(self.capacity), 2)

    def copy(self) -> DeadLetterReview:
        return DeadLetterReview(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            row_count=self.row_count,
            capacity=self.capacity,
            score=self.score,
            country=self.country,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_dead_letter_review(code: str, title: str) -> DeadLetterReview:
    """Starts a dead letter review in status open."""
    return DeadLetterReview(
        code=code,
        title=title,
        checksum="",
        row_count=0,
        capacity=0,
        score=0.0,
        country="",
        contact_email="",
        status=DeadLetterReviewStatus.OPEN,
    )


class DeadLetterReviewRule(Protocol):
    """A rule a dead letter review must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterReview) -> list[str]: ...


@dataclass
class DeadLetterReviewCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterReview) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterReviewRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterReviewScoreRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterReview) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterReviewValidator:
    """Runs every rule of a dead letter review."""

    rules: list[DeadLetterReviewRule]

    def validate(self, item: DeadLetterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_review_validator() -> DeadLetterReviewValidator:
    return DeadLetterReviewValidator(
        rules=[DeadLetterReviewCapacityRangeRule(min=64, max=120), DeadLetterReviewRequiredCodeRule(message="dead letter review needs a value"), DeadLetterReviewScoreRangeRule(min=7.1, max=4479.6)],
    )


class DeadLetterReviewStep(Protocol):
    """One step of the dead letter review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterReview, value: float) -> float: ...


@dataclass
class CountryDeadLetterReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DeadLetterReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeadLetterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterReviewRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DeadLetterReview, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentDeadLetterReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeadLetterReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterReviewEngine:
    """Runs the dead letter review steps in order and keeps a trace of each."""

    steps: list[DeadLetterReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterReview) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[DeadLetterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_review_engine() -> DeadLetterReviewEngine:
    return DeadLetterReviewEngine(
        steps=[CountryDeadLetterReviewAdjuster(factors={"west": 1.21, "north": 1.0, "east": 0.74}), CapDeadLetterReviewAdjuster(cap=6863.0), DeadLetterReviewRowCountOffsetAdjuster(weight=1.77), PercentDeadLetterReviewAdjuster(percent=23.4), RoundingDeadLetterReviewAdjuster(step=0.5)],
        trace=[],
        floor=1.2,
        ceiling=12405.0,
    )


@dataclass
class DeadLetterReviewView:
    """How screens and exports show a dead letter review."""

    code: str
    title: str
    checksum: str
    row_count: str
    capacity: str
    score_text: str
    country_text: str
    contact_email: str
    status_label: str


def to_dead_letter_review_view(item: DeadLetterReview) -> DeadLetterReviewView:
    return DeadLetterReviewView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 64),
        checksum=item.checksum,
        row_count=str(item.row_count),
        capacity=str(item.capacity),
        score_text=format(item.score, ".2f"),
        country_text=item.country,
        contact_email=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_review_views(items: list[DeadLetterReview]) -> list[DeadLetterReviewView]:
    views: list[DeadLetterReviewView] = []
    for item in items:
        views.append(to_dead_letter_review_view(item))
    return views


def sum_dead_letter_review_view(view: DeadLetterReviewView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_capacity = int(view.capacity)
    parsed_score = float(view.score_text)
    return float(parsed_row_count) + float(parsed_capacity) + parsed_score


def merge_dead_letter_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_dead_letter_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91462.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91462.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_dead_letter_review_code(code: str) -> str:
    """Puts a dead letter review code in its canonical DLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLR-"):
        return clean
    return f"DLR-{clean.replace(' ', '-')}"


def summarize_consumer_lag_quotas_for_review(items: list[ConsumerLagQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_dead_letter_reviews_from_quota(items: list[ConsumerLagQuota]) -> list[DeadLetterReview]:
    out: list[DeadLetterReview] = []
    for item in items:
        derived = new_dead_letter_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_dead_letter_review(item: DeadLetterReview) -> float:
    return consumer_lag_quota_weight(3, True)
