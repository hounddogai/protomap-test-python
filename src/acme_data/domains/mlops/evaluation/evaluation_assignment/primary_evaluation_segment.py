"""Primary evaluation segments: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_request.feature_view_batch import FeatureViewBatch
from acme_data.domains.mlops.feature_view.view_request.regional_feature_view_entry import (
    regional_feature_view_entry_bucket,
)
from acme_data.kit.text import normalize


class PrimaryEvaluationSegmentStatus(StrEnum):
    """Where a primary evaluation segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryEvaluationSegment:
    """One primary evaluation segment, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    quantity: int
    window_days: int
    job_id: str
    version: int
    accuracy: float
    owner_team: str
    freshness_hours: int
    model_id: str
    status: PrimaryEvaluationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryEvaluationSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryEvaluationSegmentStatus) -> bool:
        match self.status:
            case PrimaryEvaluationSegmentStatus.OPEN:
                return next_ == PrimaryEvaluationSegmentStatus.REOPENED
            case PrimaryEvaluationSegmentStatus.IN_REVIEW:
                match next_:
                    case PrimaryEvaluationSegmentStatus.REOPENED | PrimaryEvaluationSegmentStatus.ARCHIVED:
                        return True
                return False
            case PrimaryEvaluationSegmentStatus.RESOLVED:
                match next_:
                    case PrimaryEvaluationSegmentStatus.ARCHIVED:
                        return True
                return False
            case PrimaryEvaluationSegmentStatus.REOPENED:
                return next_ == PrimaryEvaluationSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryEvaluationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary evaluation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'primary evaluation segment'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.version) * float(self.freshness_hours), 2)

    def copy(self) -> PrimaryEvaluationSegment:
        return PrimaryEvaluationSegment(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            quantity=self.quantity,
            window_days=self.window_days,
            job_id=self.job_id,
            version=self.version,
            accuracy=self.accuracy,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_evaluation_segment(code: str, label: str) -> PrimaryEvaluationSegment:
    """Starts a primary evaluation segment in status open."""
    return PrimaryEvaluationSegment(
        code=code,
        label=label,
        contact_email="",
        quantity=0,
        window_days=0,
        job_id="",
        version=0,
        accuracy=0.0,
        owner_team="",
        freshness_hours=0,
        model_id="",
        status=PrimaryEvaluationSegmentStatus.OPEN,
    )


class PrimaryEvaluationSegmentRule(Protocol):
    """A rule a primary evaluation segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryEvaluationSegment) -> list[str]: ...


@dataclass
class PrimaryEvaluationSegmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryEvaluationSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationSegmentRequiredLabelRule:
    message: str

    def check(self, item: PrimaryEvaluationSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryEvaluationSegmentAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PrimaryEvaluationSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class PrimaryEvaluationSegmentCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryEvaluationSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryEvaluationSegmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryEvaluationSegment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryEvaluationSegmentValidator:
    """Runs every rule of a primary evaluation segment."""

    rules: list[PrimaryEvaluationSegmentRule]

    def validate(self, item: PrimaryEvaluationSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryEvaluationSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryEvaluationSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_evaluation_segment_validator() -> PrimaryEvaluationSegmentValidator:
    return PrimaryEvaluationSegmentValidator(
        rules=[PrimaryEvaluationSegmentRequiredCodeRule(message="primary evaluation segment needs an entry"), PrimaryEvaluationSegmentRequiredLabelRule(message="primary evaluation segment needs this field"), PrimaryEvaluationSegmentAllowedContactEmailRule(allowed=["strict", "weighted", "batched"]), PrimaryEvaluationSegmentCodePrefixRule(prefix="ACM"), PrimaryEvaluationSegmentQuantityRangeRule(min=120, max=1000)],
    )


def primary_evaluation_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_primary_evaluation_segment(score: float) -> str:
    """Names the band a primary evaluation segment score falls in."""
    if score < 28.9:
        return "elevated"
    if score < 40.2:
        return "minimal"
    return "critical"


def normalize_primary_evaluation_segment_code(code: str) -> str:
    """Puts a primary evaluation segment code in its canonical PES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PES-"):
        return clean
    return f"PES-{clean.replace(' ', '-')}"


def summarize_feature_view_batches_for_segment(items: list[FeatureViewBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_primary_evaluation_segments_from_batch(items: list[FeatureViewBatch]) -> list[PrimaryEvaluationSegment]:
    out: list[PrimaryEvaluationSegment] = []
    for item in items:
        derived = new_primary_evaluation_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_primary_evaluation_segment_extra(item: PrimaryEvaluationSegment) -> str:
    return regional_feature_view_entry_bucket(item.net_exposure())
