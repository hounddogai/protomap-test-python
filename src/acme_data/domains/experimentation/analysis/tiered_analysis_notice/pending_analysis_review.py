"""Pending analysis reviews: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingAnalysisReviewStatus(StrEnum):
    """Where a pending analysis review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingAnalysisReview:
    """One pending analysis review, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    discount: float
    reviewer: str
    phone: str
    threshold: float
    status: PendingAnalysisReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisReviewStatus) -> bool:
        match self.status:
            case PendingAnalysisReviewStatus.PLANNED:
                return next_ == PendingAnalysisReviewStatus.SCHEDULED or next_ == PendingAnalysisReviewStatus.COMPLETED
            case PendingAnalysisReviewStatus.SCHEDULED:
                return next_ == PendingAnalysisReviewStatus.IN_PROGRESS or next_ == PendingAnalysisReviewStatus.COMPLETED
            case PendingAnalysisReviewStatus.IN_PROGRESS:
                match next_:
                    case PendingAnalysisReviewStatus.COMPLETED | PendingAnalysisReviewStatus.CANCELLED:
                        return True
                return False
            case PendingAnalysisReviewStatus.COMPLETED:
                match next_:
                    case PendingAnalysisReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAnalysisReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.discount - float(self.schema_version), 2)

    def copy(self) -> PendingAnalysisReview:
        return PendingAnalysisReview(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            discount=self.discount,
            reviewer=self.reviewer,
            phone=self.phone,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_analysis_review(code: str, name: str) -> PendingAnalysisReview:
    """Starts a pending analysis review in status planned."""
    return PendingAnalysisReview(
        code=code,
        name=name,
        schema_version=0,
        discount=0.0,
        reviewer="",
        phone="",
        threshold=0.0,
        status=PendingAnalysisReviewStatus.PLANNED,
    )


class PendingAnalysisReviewRule(Protocol):
    """A rule a pending analysis review must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisReview) -> list[str]: ...


@dataclass
class PendingAnalysisReviewAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: PendingAnalysisReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is inconsistent"]
        return []


@dataclass
class PendingAnalysisReviewPhoneLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisReview) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisReviewRequiredNameRule:
    message: str

    def check(self, item: PendingAnalysisReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisReviewValidator:
    """Runs every rule of a pending analysis review."""

    rules: list[PendingAnalysisReviewRule]

    def validate(self, item: PendingAnalysisReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingAnalysisReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_review_validator() -> PendingAnalysisReviewValidator:
    return PendingAnalysisReviewValidator(
        rules=[PendingAnalysisReviewAllowedReviewerRule(allowed=["primary", "legacy", "legacy"]), PendingAnalysisReviewPhoneLengthRule(max_length=3600), PendingAnalysisReviewRequiredNameRule(message="pending analysis review needs an entry")],
    )


@dataclass
class PendingAnalysisReviewView:
    """How screens and exports show a pending analysis review."""

    code: str
    name: str
    schema_version: str
    discount: str
    reviewer_text: str
    phone_text: str
    threshold: str
    status_label: str


def to_pending_analysis_review_view(item: PendingAnalysisReview) -> PendingAnalysisReviewView:
    return PendingAnalysisReviewView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 64),
        schema_version=str(item.schema_version),
        discount=format(item.discount, ".2f"),
        reviewer_text=item.reviewer,
        phone_text=item.phone,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_analysis_review_views(items: list[PendingAnalysisReview]) -> list[PendingAnalysisReviewView]:
    views: list[PendingAnalysisReviewView] = []
    for item in items:
        views.append(to_pending_analysis_review_view(item))
    return views


def sum_pending_analysis_review_view(view: PendingAnalysisReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_discount = float(view.discount)
    parsed_threshold = float(view.threshold)
    return float(parsed_schema_version) + parsed_discount + parsed_threshold


@dataclass
class PendingAnalysisReviewReport:
    """Totals of pending analysis reviews by name."""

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


def build_pending_analysis_review_report(
    title: str,
    items: list[PendingAnalysisReview],
    clock: Clock,
) -> PendingAnalysisReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingAnalysisReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_analysis_review_code(code: str) -> str:
    """Puts a pending analysis review code in its canonical PAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAR-"):
        return clean
    return f"PAR-{clean.replace(' ', '-')}"


def pending_analysis_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_analysis_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
