"""Manual shadow reviews: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.primary_evaluation_tier.evaluation_snapshot import (
    evaluation_snapshot_weight,
)
from acme_data.domains.mlops.evaluation.primary_evaluation_tier.fallback_evaluation_record import (
    FallbackEvaluationRecord,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualShadowReviewStatus(StrEnum):
    """Where a manual shadow review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualShadowReview:
    """A manual shadow review. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    revision: int
    phone: str
    dataset_id: str
    ratio: float
    owner_id: str
    status: ManualShadowReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualShadowReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualShadowReviewStatus) -> bool:
        match self.status:
            case ManualShadowReviewStatus.OPEN:
                match next_:
                    case ManualShadowReviewStatus.IN_REVIEW | ManualShadowReviewStatus.ARCHIVED:
                        return True
                return False
            case ManualShadowReviewStatus.IN_REVIEW:
                match next_:
                    case ManualShadowReviewStatus.REOPENED:
                        return True
                return False
            case ManualShadowReviewStatus.RESOLVED:
                match next_:
                    case ManualShadowReviewStatus.REOPENED:
                        return True
                return False
            case ManualShadowReviewStatus.REOPENED:
                match next_:
                    case ManualShadowReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualShadowReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual shadow review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.attempts) + float(self.revision), 2)

    def copy(self) -> ManualShadowReview:
        return ManualShadowReview(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            revision=self.revision,
            phone=self.phone,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_shadow_review(code: str, title: str) -> ManualShadowReview:
    """Starts a manual shadow review in status open."""
    return ManualShadowReview(
        code=code,
        title=title,
        attempts=0,
        revision=0,
        phone="",
        dataset_id="",
        ratio=0.0,
        owner_id="",
        status=ManualShadowReviewStatus.OPEN,
    )


class ManualShadowReviewRule(Protocol):
    """A rule a manual shadow review must pass. Check returns its problems, or none."""

    def check(self, item: ManualShadowReview) -> list[str]: ...


@dataclass
class ManualShadowReviewDatasetIdLengthRule:
    max_length: int

    def check(self, item: ManualShadowReview) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowReviewPhoneLengthRule:
    max_length: int

    def check(self, item: ManualShadowReview) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowReviewCodePrefixRule:
    prefix: str

    def check(self, item: ManualShadowReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualShadowReviewRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualShadowReview) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualShadowReviewRequiredCodeRule:
    message: str

    def check(self, item: ManualShadowReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualShadowReviewCodeLengthRule:
    max_length: int

    def check(self, item: ManualShadowReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualShadowReviewValidator:
    """Runs every rule of a manual shadow review."""

    rules: list[ManualShadowReviewRule]

    def validate(self, item: ManualShadowReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualShadowReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualShadowReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_shadow_review_validator() -> ManualShadowReviewValidator:
    return ManualShadowReviewValidator(
        rules=[ManualShadowReviewDatasetIdLengthRule(max_length=1000), ManualShadowReviewPhoneLengthRule(max_length=255), ManualShadowReviewCodePrefixRule(prefix="ACM"), ManualShadowReviewRequiredDatasetIdRule(message="manual shadow review needs a value"), ManualShadowReviewRequiredCodeRule(message="manual shadow review needs an entry"), ManualShadowReviewCodeLengthRule(max_length=1000)],
    )


@dataclass
class ManualShadowReviewView:
    """How screens and exports show a manual shadow review."""

    code_text: str
    title: str
    attempts: str
    revision: str
    phone_text: str
    dataset_id: str
    ratio: str
    owner_id: str
    status_label: str


def to_manual_shadow_review_view(item: ManualShadowReview) -> ManualShadowReviewView:
    return ManualShadowReviewView(
        code_text=item.code,
        title=item.title,
        attempts=str(item.attempts),
        revision=str(item.revision),
        phone_text=item.phone,
        dataset_id=truncate(item.dataset_id, 120),
        ratio=format(item.ratio, ".2f"),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_shadow_review_views(items: list[ManualShadowReview]) -> list[ManualShadowReviewView]:
    views: list[ManualShadowReviewView] = []
    for item in items:
        views.append(to_manual_shadow_review_view(item))
    return views


def sum_manual_shadow_review_view(view: ManualShadowReviewView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_revision = int(view.revision)
    parsed_ratio = float(view.ratio)
    return float(parsed_attempts) + float(parsed_revision) + parsed_ratio


@dataclass
class ManualShadowReviewReport:
    """Totals of manual shadow reviews by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_shadow_review_report(
    title: str,
    items: list[ManualShadowReview],
    clock: Clock,
) -> ManualShadowReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualShadowReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_shadow_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_manual_shadow_review_code(code: str) -> str:
    """Puts a manual shadow review code in its canonical MSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSR-"):
        return clean
    return f"MSR-{clean.replace(' ', '-')}"


def merge_manual_shadow_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_evaluation_records_for_review(items: list[FallbackEvaluationRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_shadow_reviews_from_record(items: list[FallbackEvaluationRecord]) -> list[ManualShadowReview]:
    out: list[ManualShadowReview] = []
    for item in items:
        derived = new_manual_shadow_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_manual_shadow_review(item: ManualShadowReview) -> float:
    return evaluation_snapshot_weight(7, True)
