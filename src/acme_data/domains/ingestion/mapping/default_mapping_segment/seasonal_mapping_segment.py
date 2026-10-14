"""Seasonal mapping segments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalMappingSegmentStatus(StrEnum):
    """Where a seasonal mapping segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalMappingSegment:
    """The record of a seasonal mapping segment and its current status."""

    code: str
    title: str
    grace_days: int
    expires_at: int
    freshness_hours: int
    ceiling: float
    locale: str
    watermark: int
    feature_name: str
    batch_size: int
    threshold: float
    status: SeasonalMappingSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMappingSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMappingSegmentStatus) -> bool:
        match self.status:
            case SeasonalMappingSegmentStatus.OPEN:
                match next_:
                    case SeasonalMappingSegmentStatus.IN_REVIEW:
                        return True
                return False
            case SeasonalMappingSegmentStatus.IN_REVIEW:
                match next_:
                    case SeasonalMappingSegmentStatus.REOPENED | SeasonalMappingSegmentStatus.ARCHIVED:
                        return True
                return False
            case SeasonalMappingSegmentStatus.RESOLVED:
                return next_ == SeasonalMappingSegmentStatus.REOPENED or next_ == SeasonalMappingSegmentStatus.ARCHIVED
            case SeasonalMappingSegmentStatus.REOPENED:
                match next_:
                    case SeasonalMappingSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMappingSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal mapping segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.expires_at), 2)

    def copy(self) -> SeasonalMappingSegment:
        return SeasonalMappingSegment(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            expires_at=self.expires_at,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            locale=self.locale,
            watermark=self.watermark,
            feature_name=self.feature_name,
            batch_size=self.batch_size,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_mapping_segment(code: str, title: str) -> SeasonalMappingSegment:
    """Starts a seasonal mapping segment in status open."""
    return SeasonalMappingSegment(
        code=code,
        title=title,
        grace_days=0,
        expires_at=0,
        freshness_hours=0,
        ceiling=0.0,
        locale="",
        watermark=0,
        feature_name="",
        batch_size=0,
        threshold=0.0,
        status=SeasonalMappingSegmentStatus.OPEN,
    )


class SeasonalMappingSegmentRule(Protocol):
    """A rule a seasonal mapping segment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMappingSegment) -> list[str]: ...


@dataclass
class SeasonalMappingSegmentRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMappingSegmentRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMappingSegmentCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMappingSegmentFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMappingSegmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalMappingSegment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMappingSegmentValidator:
    """Runs every rule of a seasonal mapping segment."""

    rules: list[SeasonalMappingSegmentRule]

    def validate(self, item: SeasonalMappingSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMappingSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMappingSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_mapping_segment_validator() -> SeasonalMappingSegmentValidator:
    return SeasonalMappingSegmentValidator(
        rules=[SeasonalMappingSegmentRequiredLocaleRule(message="seasonal mapping segment needs this field"), SeasonalMappingSegmentExpiresAtRangeRule(min=64, max=3600), SeasonalMappingSegmentRequiredFeatureNameRule(message="seasonal mapping segment needs this field"), SeasonalMappingSegmentCodePrefixRule(prefix="REF"), SeasonalMappingSegmentFreshnessHoursRangeRule(min=80, max=86400), SeasonalMappingSegmentFeatureNameLengthRule(max_length=32)],
    )


class SeasonalMappingSegmentModifier(Protocol):
    """One step of the seasonal mapping segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMappingSegment, value: float) -> float: ...


@dataclass
class RoundingSeasonalMappingSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalMappingSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalMappingSegmentThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalMappingSegment, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentSeasonalMappingSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMappingSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalMappingSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMappingSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalMappingSegmentEngine:
    """Runs the seasonal mapping segment steps in order and keeps a trace of each."""

    steps: list[SeasonalMappingSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMappingSegment) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[SeasonalMappingSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_mapping_segment_engine() -> SeasonalMappingSegmentEngine:
    return SeasonalMappingSegmentEngine(
        steps=[RoundingSeasonalMappingSegmentAdjuster(step=0.5), SeasonalMappingSegmentThresholdOffsetAdjuster(weight=0.1), PercentSeasonalMappingSegmentAdjuster(percent=-21.9), CapSeasonalMappingSegmentAdjuster(cap=23738.0)],
        trace=[],
        floor=2.0,
        ceiling=46181.3,
    )


@dataclass
class SeasonalMappingSegmentReport:
    """Totals of seasonal mapping segments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_seasonal_mapping_segment_report(
    title: str,
    items: list[SeasonalMappingSegment],
    clock: Clock,
) -> SeasonalMappingSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalMappingSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_mapping_segment(score: float) -> str:
    """Names the band a seasonal mapping segment score falls in."""
    if score < 40.5:
        return "watch"
    if score < 78.0:
        return "critical"
    return "ok"


def seasonal_mapping_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
