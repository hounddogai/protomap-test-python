"""Fallback steward segments: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.preference.certification_assignment import (
    normalize_certification_assignment_code,
)
from acme_data.domains.catalogops.certification.preference.fallback_certification_preference import (
    FallbackCertificationPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackStewardSegmentStatus(StrEnum):
    """Where a fallback steward segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackStewardSegment:
    """One fallback steward segment, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    watermark: int
    batch_size: int
    archived: bool
    quantity: int
    visible: bool
    region: str
    status: FallbackStewardSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardSegmentStatus) -> bool:
        match self.status:
            case FallbackStewardSegmentStatus.DRAFT:
                return next_ == FallbackStewardSegmentStatus.PENDING or next_ == FallbackStewardSegmentStatus.CLOSED
            case FallbackStewardSegmentStatus.PENDING:
                match next_:
                    case FallbackStewardSegmentStatus.CLOSED:
                        return True
                return False
            case FallbackStewardSegmentStatus.ACTIVE:
                return next_ == FallbackStewardSegmentStatus.SUSPENDED
            case FallbackStewardSegmentStatus.SUSPENDED:
                return next_ == FallbackStewardSegmentStatus.CLOSED
        return False

    def move_to(self, next_: FallbackStewardSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback steward segment'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) * float(self.watermark), 2)

    def copy(self) -> FallbackStewardSegment:
        return FallbackStewardSegment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            batch_size=self.batch_size,
            archived=self.archived,
            quantity=self.quantity,
            visible=self.visible,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_steward_segment(code: str, title: str) -> FallbackStewardSegment:
    """Starts a fallback steward segment in status draft."""
    return FallbackStewardSegment(
        code=code,
        title=title,
        duration_minutes=0,
        watermark=0,
        batch_size=0,
        archived=False,
        quantity=0,
        visible=False,
        region="",
        status=FallbackStewardSegmentStatus.DRAFT,
    )


class FallbackStewardSegmentRule(Protocol):
    """A rule a fallback steward segment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardSegment) -> list[str]: ...


@dataclass
class FallbackStewardSegmentArchivedGuardRule:
    limit: int

    def check(self, item: FallbackStewardSegment) -> list[str]:
        if item.archived and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackStewardSegmentRequiredTitleRule:
    message: str

    def check(self, item: FallbackStewardSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardSegmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackStewardSegment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackStewardSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackStewardSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class FallbackStewardSegmentRegionLengthRule:
    max_length: int

    def check(self, item: FallbackStewardSegment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardSegmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackStewardSegment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class FallbackStewardSegmentValidator:
    """Runs every rule of a fallback steward segment."""

    rules: list[FallbackStewardSegmentRule]

    def validate(self, item: FallbackStewardSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackStewardSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_segment_validator() -> FallbackStewardSegmentValidator:
    return FallbackStewardSegmentValidator(
        rules=[FallbackStewardSegmentArchivedGuardRule(limit=86400), FallbackStewardSegmentRequiredTitleRule(message="fallback steward segment needs an entry"), FallbackStewardSegmentQuantityRangeRule(min=86400, max=86400), FallbackStewardSegmentAllowedTitleRule(allowed=["scheduled", "batched"]), FallbackStewardSegmentRegionLengthRule(max_length=64), FallbackStewardSegmentDurationMinutesRangeRule(min=16, max=120)],
    )


class FallbackStewardSegmentModifier(Protocol):
    """One step of the fallback steward segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStewardSegment, value: float) -> float: ...


@dataclass
class FlaggedFallbackStewardSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackStewardSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackStewardSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStewardSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackStewardSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackStewardSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackStewardSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStewardSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackStewardSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStewardSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackStewardSegmentEngine:
    """Runs the fallback steward segment steps in order and keeps a trace of each."""

    steps: list[FallbackStewardSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackStewardSegment) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackStewardSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_steward_segment_engine(flags: Registry) -> FallbackStewardSegmentEngine:
    return FallbackStewardSegmentEngine(
        steps=[FlaggedFallbackStewardSegmentAdjuster(flags=flags, flag="fallback-steward-segment-manual", percent=-8.3), RoundingFallbackStewardSegmentAdjuster(step=0.5), PercentFallbackStewardSegmentAdjuster(percent=-24.2), MinimumFallbackStewardSegmentAdjuster(minimum=14.0), TieredFallbackStewardSegmentAdjuster(bounds=[7239.0, 8499.0], rates=[1.12, 1.05])],
        trace=[],
        floor=4.2,
        ceiling=90668.8,
    )


@dataclass
class FallbackStewardSegmentView:
    """How screens and exports show a fallback steward segment."""

    code: str
    title_text: str
    duration_minutes: str
    watermark: str
    batch_size: str
    archived: str
    quantity_text: str
    visible: str
    region_text: str
    status_label: str


def to_fallback_steward_segment_view(item: FallbackStewardSegment) -> FallbackStewardSegmentView:
    return FallbackStewardSegmentView(
        code=item.code,
        title_text=item.title,
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        batch_size=str(item.batch_size),
        archived=f"{item.archived}",
        quantity_text=str(item.quantity),
        visible=f"{item.visible}",
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_steward_segment_views(items: list[FallbackStewardSegment]) -> list[FallbackStewardSegmentView]:
    views: list[FallbackStewardSegmentView] = []
    for item in items:
        views.append(to_fallback_steward_segment_view(item))
    return views


def sum_fallback_steward_segment_view(view: FallbackStewardSegmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_duration_minutes) + float(parsed_watermark) + float(parsed_batch_size)


@dataclass
class FallbackStewardSegmentReport:
    """Totals of fallback steward segments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_fallback_steward_segment_report(
    title: str,
    items: list[FallbackStewardSegment],
    clock: Clock,
) -> FallbackStewardSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackStewardSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_steward_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_fallback_steward_segment(score: float) -> str:
    """Names the band a fallback steward segment score falls in."""
    if score < 3.0:
        return "critical"
    if score < 24.0:
        return "elevated"
    if score < 26.0:
        return "high"
    if score < 28.7:
        return "ok"
    return "low"


def probe_fallback_steward_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-steward-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_steward_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_certification_preferences_for_segment(
    items: list[FallbackCertificationPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_fallback_steward_segments_from_preference(
    items: list[FallbackCertificationPreference],
) -> list[FallbackStewardSegment]:
    out: list[FallbackStewardSegment] = []
    for item in items:
        derived = new_fallback_steward_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_fallback_steward_segment(item: FallbackStewardSegment) -> str:
    return normalize_certification_assignment_code(item.code)
