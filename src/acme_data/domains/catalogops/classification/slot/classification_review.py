"""Classification reviews: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationReviewStatus(StrEnum):
    """Where a classification review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationReview:
    """One classification review, with what the planners need to act on it."""

    code: str
    name: str
    expires_at: int
    null_ratio: float
    row_count: int
    budget: float
    status: ClassificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationReviewStatus) -> bool:
        match self.status:
            case ClassificationReviewStatus.OPEN:
                match next_:
                    case ClassificationReviewStatus.IN_REVIEW | ClassificationReviewStatus.ARCHIVED:
                        return True
                return False
            case ClassificationReviewStatus.IN_REVIEW:
                match next_:
                    case ClassificationReviewStatus.REOPENED:
                        return True
                return False
            case ClassificationReviewStatus.RESOLVED:
                return next_ == ClassificationReviewStatus.ARCHIVED
            case ClassificationReviewStatus.REOPENED:
                return next_ == ClassificationReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: ClassificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(self.budget + float(self.expires_at), 2)

    def copy(self) -> ClassificationReview:
        return ClassificationReview(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_review(code: str, name: str) -> ClassificationReview:
    """Starts a classification review in status open."""
    return ClassificationReview(
        code=code,
        name=name,
        expires_at=0,
        null_ratio=0.0,
        row_count=0,
        budget=0.0,
        status=ClassificationReviewStatus.OPEN,
    )


class ClassificationReviewRule(Protocol):
    """A rule a classification review must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationReview) -> list[str]: ...


@dataclass
class ClassificationReviewBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationReview) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ClassificationReviewCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationReviewRequiredCodeRule:
    message: str

    def check(self, item: ClassificationReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationReviewValidator:
    """Runs every rule of a classification review."""

    rules: list[ClassificationReviewRule]

    def validate(self, item: ClassificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_review_validator() -> ClassificationReviewValidator:
    return ClassificationReviewValidator(
        rules=[ClassificationReviewBudgetRangeRule(min=9.7, max=2164.7), ClassificationReviewCodePrefixRule(prefix="X"), ClassificationReviewRequiredCodeRule(message="classification review needs a value")],
    )


@dataclass
class ClassificationReviewView:
    """How screens and exports show a classification review."""

    code: str
    name_text: str
    expires_at: str
    null_ratio: str
    row_count_text: str
    budget: str
    status_label: str


def to_classification_review_view(item: ClassificationReview) -> ClassificationReviewView:
    return ClassificationReviewView(
        code=item.code,
        name_text=item.name,
        expires_at=str(item.expires_at),
        null_ratio=format(item.null_ratio, ".2f"),
        row_count_text=str(item.row_count),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_review_views(items: list[ClassificationReview]) -> list[ClassificationReviewView]:
    views: list[ClassificationReviewView] = []
    for item in items:
        views.append(to_classification_review_view(item))
    return views


def sum_classification_review_view(view: ClassificationReviewView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_expires_at) + parsed_null_ratio + float(parsed_row_count)


@dataclass
class ClassificationReviewReport:
    """Totals of classification reviews by name."""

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


def build_classification_review_report(
    title: str,
    items: list[ClassificationReview],
    clock: Clock,
) -> ClassificationReviewReport:
    groups: dict[str, list[ClassificationReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ClassificationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_classification_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_classification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classification_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
