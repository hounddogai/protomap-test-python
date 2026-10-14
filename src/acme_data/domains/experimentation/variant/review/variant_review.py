"""Variant reviews: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_draft.exposure_tier import ExposureTier
from acme_data.domains.experimentation.exposure.exposure_draft.weighted_exposure_draft import (
    normalize_weighted_exposure_draft_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class VariantReviewStatus(StrEnum):
    """Where a variant review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class VariantReview:
    """A variant review. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    freshness_hours: int
    bytes_scanned: int
    status: VariantReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: VariantReviewStatus) -> bool:
        match self.status:
            case VariantReviewStatus.OPEN:
                return next_ == VariantReviewStatus.REOPENED
            case VariantReviewStatus.IN_REVIEW:
                match next_:
                    case VariantReviewStatus.RESOLVED | VariantReviewStatus.REOPENED:
                        return True
                return False
            case VariantReviewStatus.RESOLVED:
                match next_:
                    case VariantReviewStatus.REOPENED | VariantReviewStatus.ARCHIVED:
                        return True
                return False
            case VariantReviewStatus.REOPENED:
                return next_ == VariantReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: VariantReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'variant review'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.freshness_hours), 2)

    def copy(self) -> VariantReview:
        return VariantReview(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_review(code: str, title: str) -> VariantReview:
    """Starts a variant review in status open."""
    return VariantReview(
        code=code,
        title=title,
        feature_name="",
        freshness_hours=0,
        bytes_scanned=0,
        status=VariantReviewStatus.OPEN,
    )


class VariantReviewRule(Protocol):
    """A rule a variant review must pass. Check returns its problems, or none."""

    def check(self, item: VariantReview) -> list[str]: ...


@dataclass
class VariantReviewTitleLengthRule:
    max_length: int

    def check(self, item: VariantReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantReviewCodePrefixRule:
    prefix: str

    def check(self, item: VariantReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantReviewFeatureNameLengthRule:
    max_length: int

    def check(self, item: VariantReview) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantReviewValidator:
    """Runs every rule of a variant review."""

    rules: list[VariantReviewRule]

    def validate(self, item: VariantReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_review_validator() -> VariantReviewValidator:
    return VariantReviewValidator(
        rules=[VariantReviewTitleLengthRule(max_length=16), VariantReviewCodePrefixRule(prefix="Q"), VariantReviewFeatureNameLengthRule(max_length=16)],
    )


@dataclass
class VariantReviewView:
    """How screens and exports show a variant review."""

    code_text: str
    title: str
    feature_name: str
    freshness_hours: str
    bytes_scanned: str
    status_label: str


def to_variant_review_view(item: VariantReview) -> VariantReviewView:
    return VariantReviewView(
        code_text=item.code,
        title=item.title,
        feature_name=item.feature_name,
        freshness_hours=str(item.freshness_hours),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_variant_review_views(items: list[VariantReview]) -> list[VariantReviewView]:
    views: list[VariantReviewView] = []
    for item in items:
        views.append(to_variant_review_view(item))
    return views


def sum_variant_review_view(view: VariantReviewView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_freshness_hours) + float(parsed_bytes_scanned)


def variant_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_variant_review_code(code: str) -> str:
    """Puts a variant review code in its canonical VR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VR-"):
        return clean
    return f"VR-{clean.replace(' ', '-')}"


def variant_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_variant_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_exposure_tiers_for_review(items: list[ExposureTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_variant_reviews_from_tier(items: list[ExposureTier]) -> list[VariantReview]:
    out: list[VariantReview] = []
    for item in items:
        derived = new_variant_review(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_variant_review(item: VariantReview) -> str:
    return normalize_weighted_exposure_draft_code(item.code)
