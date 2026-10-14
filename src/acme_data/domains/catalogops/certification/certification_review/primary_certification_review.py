"""Primary certification reviews: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryCertificationReviewStatus(StrEnum):
    """Where a primary certification review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryCertificationReview:
    """A primary certification review. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    active: bool
    summary: str
    model_id: str
    quantity: int
    dataset_id: str
    status: PrimaryCertificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationReviewStatus) -> bool:
        match self.status:
            case PrimaryCertificationReviewStatus.IDLE:
                match next_:
                    case PrimaryCertificationReviewStatus.DRAINING | PrimaryCertificationReviewStatus.STOPPED:
                        return True
                return False
            case PrimaryCertificationReviewStatus.WARMING:
                return next_ == PrimaryCertificationReviewStatus.DRAINING or next_ == PrimaryCertificationReviewStatus.STOPPED
            case PrimaryCertificationReviewStatus.READY:
                match next_:
                    case PrimaryCertificationReviewStatus.DRAINING:
                        return True
                return False
            case PrimaryCertificationReviewStatus.DRAINING:
                match next_:
                    case PrimaryCertificationReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary certification review'} {self.code}"

    def net_value(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> PrimaryCertificationReview:
        return PrimaryCertificationReview(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            active=self.active,
            summary=self.summary,
            model_id=self.model_id,
            quantity=self.quantity,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_certification_review(code: str, label: str) -> PrimaryCertificationReview:
    """Starts a primary certification review in status idle."""
    return PrimaryCertificationReview(
        code=code,
        label=label,
        maximum=0.0,
        active=False,
        summary="",
        model_id="",
        quantity=0,
        dataset_id="",
        status=PrimaryCertificationReviewStatus.IDLE,
    )


class PrimaryCertificationReviewRule(Protocol):
    """A rule a primary certification review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationReview) -> list[str]: ...


@dataclass
class PrimaryCertificationReviewCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationReviewRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryCertificationReview) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationReviewQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCertificationReview) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCertificationReviewMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCertificationReview) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCertificationReviewValidator:
    """Runs every rule of a primary certification review."""

    rules: list[PrimaryCertificationReviewRule]

    def validate(self, item: PrimaryCertificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_review_validator() -> PrimaryCertificationReviewValidator:
    return PrimaryCertificationReviewValidator(
        rules=[PrimaryCertificationReviewCodeLengthRule(max_length=16), PrimaryCertificationReviewRequiredSummaryRule(message="primary certification review needs this field"), PrimaryCertificationReviewQuantityRangeRule(min=32, max=86400), PrimaryCertificationReviewMaximumRangeRule(min=0.2, max=3102.9)],
    )


@dataclass
class PrimaryCertificationReviewView:
    """How screens and exports show a primary certification review."""

    code: str
    label_text: str
    maximum: str
    active: str
    summary_text: str
    model_id: str
    quantity_text: str
    dataset_id_text: str
    status_label: str


def to_primary_certification_review_view(item: PrimaryCertificationReview) -> PrimaryCertificationReviewView:
    return PrimaryCertificationReviewView(
        code=item.code,
        label_text=item.label,
        maximum=format(item.maximum, ".2f"),
        active=f"{item.active}",
        summary_text=item.summary,
        model_id=truncate(item.model_id, 64),
        quantity_text=str(item.quantity),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_certification_review_views(
    items: list[PrimaryCertificationReview],
) -> list[PrimaryCertificationReviewView]:
    views: list[PrimaryCertificationReviewView] = []
    for item in items:
        views.append(to_primary_certification_review_view(item))
    return views


def sum_primary_certification_review_view(view: PrimaryCertificationReviewView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_quantity = int(view.quantity_text)
    return parsed_maximum + float(parsed_quantity)


def primary_certification_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_primary_certification_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_certification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-certification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_certification_review(score: float) -> str:
    """Names the band a primary certification review score falls in."""
    if score < 5.8:
        return "watch"
    if score < 28.1:
        return "high"
    if score < 52.4:
        return "medium"
    if score < 66.5:
        return "minimal"
    return "critical"
