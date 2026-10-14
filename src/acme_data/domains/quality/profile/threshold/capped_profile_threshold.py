"""Capped profile thresholds: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.reservation.adaptive_check_run_reservation import (
    adaptive_check_run_reservation_bucket,
)
from acme_data.domains.quality.check_run.reservation.rolling_check_run_segment import RollingCheckRunSegment
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedProfileThresholdStatus(StrEnum):
    """Where a capped profile threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedProfileThreshold:
    """A capped profile threshold. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    region: str
    tags: list[str]
    score: float
    status: CappedProfileThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedProfileThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedProfileThresholdStatus) -> bool:
        match self.status:
            case CappedProfileThresholdStatus.OPEN:
                return next_ == CappedProfileThresholdStatus.IN_REVIEW or next_ == CappedProfileThresholdStatus.ARCHIVED
            case CappedProfileThresholdStatus.IN_REVIEW:
                match next_:
                    case CappedProfileThresholdStatus.ARCHIVED:
                        return True
                return False
            case CappedProfileThresholdStatus.RESOLVED:
                match next_:
                    case CappedProfileThresholdStatus.REOPENED | CappedProfileThresholdStatus.ARCHIVED:
                        return True
                return False
            case CappedProfileThresholdStatus.REOPENED:
                return next_ == CappedProfileThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedProfileThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped profile threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped profile threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedProfileThreshold:
        return CappedProfileThreshold(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            region=self.region,
            tags=self.tags,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_profile_threshold(code: str, title: str) -> CappedProfileThreshold:
    """Starts a capped profile threshold in status open."""
    return CappedProfileThreshold(
        code=code,
        title=title,
        checksum="",
        region="",
        tags=[],
        score=0.0,
        status=CappedProfileThresholdStatus.OPEN,
    )


class CappedProfileThresholdRule(Protocol):
    """A rule a capped profile threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedProfileThreshold) -> list[str]: ...


@dataclass
class CappedProfileThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: CappedProfileThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileThresholdTitleLengthRule:
    max_length: int

    def check(self, item: CappedProfileThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileThresholdRequiredRegionRule:
    message: str

    def check(self, item: CappedProfileThreshold) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileThresholdRegionLengthRule:
    max_length: int

    def check(self, item: CappedProfileThreshold) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileThresholdRequiredTitleRule:
    message: str

    def check(self, item: CappedProfileThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedProfileThresholdCodePrefixRule:
    prefix: str

    def check(self, item: CappedProfileThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedProfileThresholdValidator:
    """Runs every rule of a capped profile threshold."""

    rules: list[CappedProfileThresholdRule]

    def validate(self, item: CappedProfileThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedProfileThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedProfileThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_profile_threshold_validator() -> CappedProfileThresholdValidator:
    return CappedProfileThresholdValidator(
        rules=[CappedProfileThresholdChecksumLengthRule(max_length=80), CappedProfileThresholdTitleLengthRule(max_length=1000), CappedProfileThresholdRequiredRegionRule(message="capped profile threshold needs this field"), CappedProfileThresholdRegionLengthRule(max_length=86400), CappedProfileThresholdRequiredTitleRule(message="capped profile threshold needs this field"), CappedProfileThresholdCodePrefixRule(prefix="OPS")],
    )


@dataclass
class CappedProfileThresholdView:
    """How screens and exports show a capped profile threshold."""

    code_text: str
    title: str
    checksum: str
    region: str
    score: str
    status_label: str


def to_capped_profile_threshold_view(item: CappedProfileThreshold) -> CappedProfileThresholdView:
    return CappedProfileThresholdView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 120),
        checksum=item.checksum,
        region=item.region,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_profile_threshold_views(items: list[CappedProfileThreshold]) -> list[CappedProfileThresholdView]:
    views: list[CappedProfileThresholdView] = []
    for item in items:
        views.append(to_capped_profile_threshold_view(item))
    return views


def sum_capped_profile_threshold_view(view: CappedProfileThresholdView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def capped_profile_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_capped_profile_threshold(score: float) -> str:
    """Names the band a capped profile threshold score falls in."""
    if score < 10.7:
        return "elevated"
    if score < 78.0:
        return "low"
    return "critical"


def capped_profile_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_capped_profile_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_check_run_segments_for_threshold(items: list[RollingCheckRunSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_profile_thresholds_from_segment(
    items: list[RollingCheckRunSegment],
) -> list[CappedProfileThreshold]:
    out: list[CappedProfileThreshold] = []
    for item in items:
        derived = new_capped_profile_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_capped_profile_threshold(item: CappedProfileThreshold) -> str:
    return adaptive_check_run_reservation_bucket(item.measured_value())
