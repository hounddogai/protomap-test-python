"""Lenient view reviews: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientViewReviewStatus(StrEnum):
    """Where a lenient view review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientViewReview:
    """One lenient view review, with what the planners need to act on it."""

    code: str
    name: str
    description: str
    segment: str
    schema_version: int
    duration_minutes: int
    starts_at: int
    status: LenientViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientViewReviewStatus) -> bool:
        match self.status:
            case LenientViewReviewStatus.PLANNED:
                return next_ == LenientViewReviewStatus.IN_PROGRESS
            case LenientViewReviewStatus.SCHEDULED:
                return next_ == LenientViewReviewStatus.IN_PROGRESS or next_ == LenientViewReviewStatus.COMPLETED
            case LenientViewReviewStatus.IN_PROGRESS:
                match next_:
                    case LenientViewReviewStatus.CANCELLED:
                        return True
                return False
            case LenientViewReviewStatus.COMPLETED:
                match next_:
                    case LenientViewReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'lenient view review'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.schema_version), 2)

    def copy(self) -> LenientViewReview:
        return LenientViewReview(
            code=self.code,
            name=self.name,
            description=self.description,
            segment=self.segment,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_view_review(code: str, name: str) -> LenientViewReview:
    """Starts a lenient view review in status planned."""
    return LenientViewReview(
        code=code,
        name=name,
        description="",
        segment="",
        schema_version=0,
        duration_minutes=0,
        starts_at=0,
        status=LenientViewReviewStatus.PLANNED,
    )


class LenientViewReviewRule(Protocol):
    """A rule a lenient view review must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewReview) -> list[str]: ...


@dataclass
class LenientViewReviewDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientViewReview) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientViewReviewRequiredNameRule:
    message: str

    def check(self, item: LenientViewReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewReviewAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: LenientViewReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is duplicated"]
        return []


@dataclass
class LenientViewReviewSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientViewReview) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientViewReviewValidator:
    """Runs every rule of a lenient view review."""

    rules: list[LenientViewReviewRule]

    def validate(self, item: LenientViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_review_validator() -> LenientViewReviewValidator:
    return LenientViewReviewValidator(
        rules=[LenientViewReviewDurationMinutesRangeRule(min=80, max=255), LenientViewReviewRequiredNameRule(message="lenient view review needs an entry"), LenientViewReviewAllowedSegmentRule(allowed=["scheduled", "lenient"]), LenientViewReviewSchemaVersionRangeRule(min=64, max=255)],
    )


@dataclass
class LenientViewReviewView:
    """How screens and exports show a lenient view review."""

    code: str
    name_text: str
    description: str
    segment: str
    schema_version: str
    duration_minutes: str
    starts_at: str
    status_label: str


def to_lenient_view_review_view(item: LenientViewReview) -> LenientViewReviewView:
    return LenientViewReviewView(
        code=item.code,
        name_text=item.name,
        description=truncate(item.description, 80),
        segment=item.segment,
        schema_version=str(item.schema_version),
        duration_minutes=str(item.duration_minutes),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_review_views(items: list[LenientViewReview]) -> list[LenientViewReviewView]:
    views: list[LenientViewReviewView] = []
    for item in items:
        views.append(to_lenient_view_review_view(item))
    return views


def sum_lenient_view_review_view(view: LenientViewReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_schema_version) + float(parsed_duration_minutes) + float(parsed_starts_at)


def probe_lenient_view_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-view-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_view_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_lenient_view_review_code(code: str) -> str:
    """Puts a lenient view review code in its canonical LVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVR-"):
        return clean
    return f"LVR-{clean.replace(' ', '-')}"


def merge_lenient_view_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
