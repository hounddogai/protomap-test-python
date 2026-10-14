"""Weighted dead letter segments: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_variance.global_dead_letter_forecast import (
    GlobalDeadLetterForecast,
)
from acme_data.domains.streaming.dead_letter.letter_variance.lenient_dead_letter_override import (
    normalize_lenient_dead_letter_override_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class WeightedDeadLetterSegmentStatus(StrEnum):
    """Where a weighted dead letter segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedDeadLetterSegment:
    """A weighted dead letter segment. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    owner_team: str
    region: str
    score: float
    status: WeightedDeadLetterSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeadLetterSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeadLetterSegmentStatus) -> bool:
        match self.status:
            case WeightedDeadLetterSegmentStatus.NEW:
                return next_ == WeightedDeadLetterSegmentStatus.QUEUED or next_ == WeightedDeadLetterSegmentStatus.RUNNING
            case WeightedDeadLetterSegmentStatus.QUEUED:
                return next_ == WeightedDeadLetterSegmentStatus.RUNNING
            case WeightedDeadLetterSegmentStatus.RUNNING:
                return next_ == WeightedDeadLetterSegmentStatus.DONE or next_ == WeightedDeadLetterSegmentStatus.FAILED
            case WeightedDeadLetterSegmentStatus.DONE:
                match next_:
                    case WeightedDeadLetterSegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeadLetterSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dead letter segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted dead letter segment'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> WeightedDeadLetterSegment:
        return WeightedDeadLetterSegment(
            code=self.code,
            title=self.title,
            country=self.country,
            owner_team=self.owner_team,
            region=self.region,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_dead_letter_segment(code: str, title: str) -> WeightedDeadLetterSegment:
    """Starts a weighted dead letter segment in status new."""
    return WeightedDeadLetterSegment(
        code=code,
        title=title,
        country="",
        owner_team="",
        region="",
        score=0.0,
        status=WeightedDeadLetterSegmentStatus.NEW,
    )


class WeightedDeadLetterSegmentRule(Protocol):
    """A rule a weighted dead letter segment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeadLetterSegment) -> list[str]: ...


@dataclass
class WeightedDeadLetterSegmentRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedDeadLetterSegment) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeadLetterSegmentCodePrefixRule:
    prefix: str

    def check(self, item: WeightedDeadLetterSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedDeadLetterSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: WeightedDeadLetterSegment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDeadLetterSegmentCountryLengthRule:
    max_length: int

    def check(self, item: WeightedDeadLetterSegment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeadLetterSegmentValidator:
    """Runs every rule of a weighted dead letter segment."""

    rules: list[WeightedDeadLetterSegmentRule]

    def validate(self, item: WeightedDeadLetterSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedDeadLetterSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeadLetterSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_dead_letter_segment_validator() -> WeightedDeadLetterSegmentValidator:
    return WeightedDeadLetterSegmentValidator(
        rules=[WeightedDeadLetterSegmentRequiredOwnerTeamRule(message="weighted dead letter segment needs a value"), WeightedDeadLetterSegmentCodePrefixRule(prefix="ACM"), WeightedDeadLetterSegmentScoreRangeRule(min=7.7, max=1216.9), WeightedDeadLetterSegmentCountryLengthRule(max_length=255)],
    )


@dataclass
class WeightedDeadLetterSegmentView:
    """How screens and exports show a weighted dead letter segment."""

    code: str
    title: str
    country_text: str
    owner_team: str
    region: str
    score: str
    status_label: str


def to_weighted_dead_letter_segment_view(item: WeightedDeadLetterSegment) -> WeightedDeadLetterSegmentView:
    return WeightedDeadLetterSegmentView(
        code=item.code,
        title=item.title,
        country_text=item.country,
        owner_team=truncate(item.owner_team, 40),
        region=truncate(item.region, 120),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dead_letter_segment_views(
    items: list[WeightedDeadLetterSegment],
) -> list[WeightedDeadLetterSegmentView]:
    views: list[WeightedDeadLetterSegmentView] = []
    for item in items:
        views.append(to_weighted_dead_letter_segment_view(item))
    return views


def sum_weighted_dead_letter_segment_view(view: WeightedDeadLetterSegmentView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def classify_weighted_dead_letter_segment(score: float) -> str:
    """Names the band a weighted dead letter segment score falls in."""
    if score < 19.4:
        return "low"
    if score < 32.7:
        return "high"
    if score < 52.9:
        return "elevated"
    if score < 60.8:
        return "medium"
    return "ok"


def merge_weighted_dead_letter_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_dead_letter_segment_code(code: str) -> str:
    """Puts a weighted dead letter segment code in its canonical WDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDLS-"):
        return clean
    return f"WDLS-{clean.replace(' ', '-')}"


def summarize_global_dead_letter_forecasts_for_segment(items: list[GlobalDeadLetterForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_weighted_dead_letter_segments_from_forecast(
    items: list[GlobalDeadLetterForecast],
) -> list[WeightedDeadLetterSegment]:
    out: list[WeightedDeadLetterSegment] = []
    for item in items:
        derived = new_weighted_dead_letter_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_weighted_dead_letter_segment(item: WeightedDeadLetterSegment) -> str:
    return normalize_lenient_dead_letter_override_code(item.code)
