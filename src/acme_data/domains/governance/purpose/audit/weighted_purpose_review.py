"""Weighted purpose reviews: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.entry.consent_override import ConsentOverride
from acme_data.domains.governance.consent.entry.regional_consent_plan import classify_regional_consent_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedPurposeReviewStatus(StrEnum):
    """Where a weighted purpose review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedPurposeReview:
    """One weighted purpose review, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    ceiling: float
    model_id: str
    version: int
    watermark: int
    phone: str
    reviewer: str
    owner_team: str
    status: WeightedPurposeReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeReviewStatus) -> bool:
        match self.status:
            case WeightedPurposeReviewStatus.OPEN:
                match next_:
                    case WeightedPurposeReviewStatus.IN_REVIEW | WeightedPurposeReviewStatus.RESOLVED:
                        return True
                return False
            case WeightedPurposeReviewStatus.IN_REVIEW:
                match next_:
                    case WeightedPurposeReviewStatus.REOPENED | WeightedPurposeReviewStatus.ARCHIVED:
                        return True
                return False
            case WeightedPurposeReviewStatus.RESOLVED:
                return next_ == WeightedPurposeReviewStatus.ARCHIVED
            case WeightedPurposeReviewStatus.REOPENED:
                return next_ == WeightedPurposeReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedPurposeReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.revision) - float(self.watermark), 2)

    def copy(self) -> WeightedPurposeReview:
        return WeightedPurposeReview(
            code=self.code,
            title=self.title,
            revision=self.revision,
            ceiling=self.ceiling,
            model_id=self.model_id,
            version=self.version,
            watermark=self.watermark,
            phone=self.phone,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_purpose_review(code: str, title: str) -> WeightedPurposeReview:
    """Starts a weighted purpose review in status open."""
    return WeightedPurposeReview(
        code=code,
        title=title,
        revision=0,
        ceiling=0.0,
        model_id="",
        version=0,
        watermark=0,
        phone="",
        reviewer="",
        owner_team="",
        status=WeightedPurposeReviewStatus.OPEN,
    )


class WeightedPurposeReviewRule(Protocol):
    """A rule a weighted purpose review must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPurposeReview) -> list[str]: ...


@dataclass
class WeightedPurposeReviewModelIdLengthRule:
    max_length: int

    def check(self, item: WeightedPurposeReview) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPurposeReviewTitleLengthRule:
    max_length: int

    def check(self, item: WeightedPurposeReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPurposeReviewRequiredModelIdRule:
    message: str

    def check(self, item: WeightedPurposeReview) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeReviewValidator:
    """Runs every rule of a weighted purpose review."""

    rules: list[WeightedPurposeReviewRule]

    def validate(self, item: WeightedPurposeReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedPurposeReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPurposeReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_purpose_review_validator() -> WeightedPurposeReviewValidator:
    return WeightedPurposeReviewValidator(
        rules=[WeightedPurposeReviewModelIdLengthRule(max_length=16), WeightedPurposeReviewTitleLengthRule(max_length=255), WeightedPurposeReviewRequiredModelIdRule(message="weighted purpose review needs a value")],
    )


@dataclass
class WeightedPurposeReviewView:
    """How screens and exports show a weighted purpose review."""

    code: str
    title: str
    revision: str
    ceiling: str
    model_id_text: str
    version: str
    watermark: str
    phone: str
    reviewer_text: str
    owner_team_text: str
    status_label: str


def to_weighted_purpose_review_view(item: WeightedPurposeReview) -> WeightedPurposeReviewView:
    return WeightedPurposeReviewView(
        code=truncate(item.code, 40),
        title=item.title,
        revision=str(item.revision),
        ceiling=format(item.ceiling, ".2f"),
        model_id_text=truncate(item.model_id, 64),
        version=str(item.version),
        watermark=str(item.watermark),
        phone=item.phone,
        reviewer_text=item.reviewer,
        owner_team_text=truncate(item.owner_team, 120),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_purpose_review_views(items: list[WeightedPurposeReview]) -> list[WeightedPurposeReviewView]:
    views: list[WeightedPurposeReviewView] = []
    for item in items:
        views.append(to_weighted_purpose_review_view(item))
    return views


def sum_weighted_purpose_review_view(view: WeightedPurposeReviewView) -> float:
    parsed_revision = int(view.revision)
    parsed_ceiling = float(view.ceiling)
    parsed_version = int(view.version)
    return float(parsed_revision) + parsed_ceiling + float(parsed_version)


@dataclass
class WeightedPurposeReviewReport:
    """Totals of weighted purpose reviews by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_purpose_review_report(
    title: str,
    items: list[WeightedPurposeReview],
    clock: Clock,
) -> WeightedPurposeReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedPurposeReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_purpose_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def weighted_purpose_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_consent_overrides_for_review(items: list[ConsentOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_purpose_reviews_from_override(items: list[ConsentOverride]) -> list[WeightedPurposeReview]:
    out: list[WeightedPurposeReview] = []
    for item in items:
        derived = new_weighted_purpose_review(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_weighted_purpose_review(item: WeightedPurposeReview) -> str:
    return classify_regional_consent_plan(item.projected_total())
