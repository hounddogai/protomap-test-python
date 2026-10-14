"""Primary profile reviews: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryProfileReviewStatus(StrEnum):
    """Where a primary profile review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryProfileReview:
    """A primary profile review. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    phone: str
    column: str
    score: float
    status: PrimaryProfileReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileReviewStatus) -> bool:
        match self.status:
            case PrimaryProfileReviewStatus.PROPOSED:
                return next_ == PrimaryProfileReviewStatus.REJECTED or next_ == PrimaryProfileReviewStatus.WITHDRAWN
            case PrimaryProfileReviewStatus.APPROVED:
                return next_ == PrimaryProfileReviewStatus.REJECTED
            case PrimaryProfileReviewStatus.REJECTED:
                return next_ == PrimaryProfileReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryProfileReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryProfileReview:
        return PrimaryProfileReview(
            code=self.code,
            label=self.label,
            notes=self.notes,
            phone=self.phone,
            column=self.column,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_profile_review(code: str, label: str) -> PrimaryProfileReview:
    """Starts a primary profile review in status proposed."""
    return PrimaryProfileReview(
        code=code,
        label=label,
        notes="",
        phone="",
        column="",
        score=0.0,
        status=PrimaryProfileReviewStatus.PROPOSED,
    )


class PrimaryProfileReviewRule(Protocol):
    """A rule a primary profile review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileReview) -> list[str]: ...


@dataclass
class PrimaryProfileReviewRequiredCodeRule:
    message: str

    def check(self, item: PrimaryProfileReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileReviewRequiredPhoneRule:
    message: str

    def check(self, item: PrimaryProfileReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileReviewNotesLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileReview) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileReviewRequiredNotesRule:
    message: str

    def check(self, item: PrimaryProfileReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileReviewCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileReviewCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryProfileReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryProfileReviewValidator:
    """Runs every rule of a primary profile review."""

    rules: list[PrimaryProfileReviewRule]

    def validate(self, item: PrimaryProfileReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_review_validator() -> PrimaryProfileReviewValidator:
    return PrimaryProfileReviewValidator(
        rules=[PrimaryProfileReviewRequiredCodeRule(message="primary profile review needs an entry"), PrimaryProfileReviewRequiredPhoneRule(message="primary profile review needs an entry"), PrimaryProfileReviewNotesLengthRule(max_length=120), PrimaryProfileReviewRequiredNotesRule(message="primary profile review needs this field"), PrimaryProfileReviewCodeLengthRule(max_length=32), PrimaryProfileReviewCodePrefixRule(prefix="OPS")],
    )


class PrimaryProfileReviewModifier(Protocol):
    """One step of the primary profile review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryProfileReview, value: float) -> float: ...


@dataclass
class TieredPrimaryProfileReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryProfileReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryProfileReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryProfileReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryProfileReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryProfileReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryProfileReviewEngine:
    """Runs the primary profile review steps in order and keeps a trace of each."""

    steps: list[PrimaryProfileReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryProfileReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryProfileReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_profile_review_engine() -> PrimaryProfileReviewEngine:
    return PrimaryProfileReviewEngine(
        steps=[TieredPrimaryProfileReviewAdjuster(bounds=[6018.0, 6128.0, 6274.0, 8244.0], rates=[1.11, 0.88, 0.97, 1.17]), RoundingPrimaryProfileReviewAdjuster(step=1.0), CapPrimaryProfileReviewAdjuster(cap=46985.0)],
        trace=[],
        floor=1.7,
        ceiling=97727.9,
    )


@dataclass
class PrimaryProfileReviewView:
    """How screens and exports show a primary profile review."""

    code: str
    label: str
    notes: str
    phone: str
    column: str
    score_text: str
    status_label: str


def to_primary_profile_review_view(item: PrimaryProfileReview) -> PrimaryProfileReviewView:
    return PrimaryProfileReviewView(
        code=item.code,
        label=item.label,
        notes=truncate(item.notes, 120),
        phone=item.phone,
        column=item.column,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_profile_review_views(items: list[PrimaryProfileReview]) -> list[PrimaryProfileReviewView]:
    views: list[PrimaryProfileReviewView] = []
    for item in items:
        views.append(to_primary_profile_review_view(item))
    return views


def sum_primary_profile_review_view(view: PrimaryProfileReviewView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


def classify_primary_profile_review(score: float) -> str:
    """Names the band a primary profile review score falls in."""
    if score < 57.5:
        return "watch"
    if score < 82.2:
        return "ok"
    if score < 99.6:
        return "minimal"
    return "high"


def primary_profile_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
