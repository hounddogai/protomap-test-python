"""Pending snapshot reviews: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.segment.notebook_override import classify_notebook_override
from acme_data.domains.notebooks.notebook.segment.notebook_rule import NotebookRule
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingSnapshotReviewStatus(StrEnum):
    """Where a pending snapshot review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingSnapshotReview:
    """A pending snapshot review. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    margin: float
    currency: str
    discount: float
    status: PendingSnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotReviewStatus) -> bool:
        match self.status:
            case PendingSnapshotReviewStatus.PLANNED:
                match next_:
                    case PendingSnapshotReviewStatus.SCHEDULED | PendingSnapshotReviewStatus.IN_PROGRESS:
                        return True
                return False
            case PendingSnapshotReviewStatus.SCHEDULED:
                match next_:
                    case PendingSnapshotReviewStatus.COMPLETED | PendingSnapshotReviewStatus.CANCELLED:
                        return True
                return False
            case PendingSnapshotReviewStatus.IN_PROGRESS:
                match next_:
                    case PendingSnapshotReviewStatus.COMPLETED | PendingSnapshotReviewStatus.CANCELLED:
                        return True
                return False
            case PendingSnapshotReviewStatus.COMPLETED:
                match next_:
                    case PendingSnapshotReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingSnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.margin - self.discount, 2)

    def copy(self) -> PendingSnapshotReview:
        return PendingSnapshotReview(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            margin=self.margin,
            currency=self.currency,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_snapshot_review(code: str, title: str) -> PendingSnapshotReview:
    """Starts a pending snapshot review in status planned."""
    return PendingSnapshotReview(
        code=code,
        title=title,
        reviewer="",
        margin=0.0,
        currency="",
        discount=0.0,
        status=PendingSnapshotReviewStatus.PLANNED,
    )


class PendingSnapshotReviewRule(Protocol):
    """A rule a pending snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: PendingSnapshotReview) -> list[str]: ...


@dataclass
class PendingSnapshotReviewCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotReview) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotReviewMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingSnapshotReview) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PendingSnapshotReviewRequiredTitleRule:
    message: str

    def check(self, item: PendingSnapshotReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSnapshotReviewDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingSnapshotReview) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingSnapshotReviewTitleLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotReviewValidator:
    """Runs every rule of a pending snapshot review."""

    rules: list[PendingSnapshotReviewRule]

    def validate(self, item: PendingSnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingSnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_snapshot_review_validator() -> PendingSnapshotReviewValidator:
    return PendingSnapshotReviewValidator(
        rules=[PendingSnapshotReviewCurrencyLengthRule(max_length=32), PendingSnapshotReviewMarginRangeRule(min=6.0, max=4825.6), PendingSnapshotReviewRequiredTitleRule(message="pending snapshot review needs this field"), PendingSnapshotReviewDiscountRangeRule(min=7.1, max=3212.6), PendingSnapshotReviewTitleLengthRule(max_length=120)],
    )


class PendingSnapshotReviewAdjuster(Protocol):
    """One step of the pending snapshot review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotReview, value: float) -> float: ...


@dataclass
class MinimumPendingSnapshotReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSnapshotReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitlePendingSnapshotReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingSnapshotReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingSnapshotReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingSnapshotReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingSnapshotReviewMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PendingSnapshotReview, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class PendingSnapshotReviewEngine:
    """Runs the pending snapshot review steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingSnapshotReview) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PendingSnapshotReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_snapshot_review_engine(flags: Registry) -> PendingSnapshotReviewEngine:
    return PendingSnapshotReviewEngine(
        steps=[MinimumPendingSnapshotReviewAdjuster(minimum=49.6), TitlePendingSnapshotReviewAdjuster(factors={"east": 1.32, "retail": 1.28}), FlaggedPendingSnapshotReviewAdjuster(flags=flags, flag="pending-snapshot-review-strict", percent=-7.2), PendingSnapshotReviewMarginOffsetAdjuster(weight=0.46)],
        trace=[],
        floor=2.9,
        ceiling=71296.9,
    )


@dataclass
class PendingSnapshotReviewView:
    """How screens and exports show a pending snapshot review."""

    code_text: str
    title: str
    reviewer: str
    margin: str
    currency: str
    discount_text: str
    status_label: str


def to_pending_snapshot_review_view(item: PendingSnapshotReview) -> PendingSnapshotReviewView:
    return PendingSnapshotReviewView(
        code_text=item.code,
        title=item.title,
        reviewer=item.reviewer,
        margin=format(item.margin, ".2f"),
        currency=truncate(item.currency, 64),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_snapshot_review_views(items: list[PendingSnapshotReview]) -> list[PendingSnapshotReviewView]:
    views: list[PendingSnapshotReviewView] = []
    for item in items:
        views.append(to_pending_snapshot_review_view(item))
    return views


def sum_pending_snapshot_review_view(view: PendingSnapshotReviewView) -> float:
    parsed_margin = float(view.margin)
    parsed_discount = float(view.discount_text)
    return parsed_margin + parsed_discount


def pending_snapshot_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def pending_snapshot_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_snapshot_review(score: float) -> str:
    """Names the band a pending snapshot review score falls in."""
    if score < 9.1:
        return "high"
    if score < 93.3:
        return "elevated"
    return "medium"


def pending_snapshot_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20725.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20725.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_notebook_rules_for_review(items: list[NotebookRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_snapshot_reviews_from_rule(items: list[NotebookRule]) -> list[PendingSnapshotReview]:
    out: list[PendingSnapshotReview] = []
    for item in items:
        derived = new_pending_snapshot_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_pending_snapshot_review(item: PendingSnapshotReview) -> str:
    return classify_notebook_override(item.net_total())
