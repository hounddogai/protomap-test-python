"""Seasonal profile segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalProfileSegmentStatus(StrEnum):
    """Where a seasonal profile segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalProfileSegment:
    """The record of a seasonal profile segment and its current status."""

    code: str
    title: str
    pinned: bool
    starts_at: int
    feature_name: str
    owner_id: str
    channel: str
    capacity: int
    status: SeasonalProfileSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalProfileSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalProfileSegmentStatus) -> bool:
        match self.status:
            case SeasonalProfileSegmentStatus.REQUESTED:
                match next_:
                    case SeasonalProfileSegmentStatus.REVOKED | SeasonalProfileSegmentStatus.EXPIRED:
                        return True
                return False
            case SeasonalProfileSegmentStatus.GRANTED:
                return next_ == SeasonalProfileSegmentStatus.REVOKED
            case SeasonalProfileSegmentStatus.REVOKED:
                match next_:
                    case SeasonalProfileSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalProfileSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal profile segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal profile segment'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) + float(self.capacity), 2)

    def copy(self) -> SeasonalProfileSegment:
        return SeasonalProfileSegment(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            channel=self.channel,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_profile_segment(code: str, title: str) -> SeasonalProfileSegment:
    """Starts a seasonal profile segment in status requested."""
    return SeasonalProfileSegment(
        code=code,
        title=title,
        pinned=False,
        starts_at=0,
        feature_name="",
        owner_id="",
        channel="",
        capacity=0,
        status=SeasonalProfileSegmentStatus.REQUESTED,
    )


class SeasonalProfileSegmentRule(Protocol):
    """A rule a seasonal profile segment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalProfileSegment) -> list[str]: ...


@dataclass
class SeasonalProfileSegmentCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalProfileSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalProfileSegmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalProfileSegment) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalProfileSegmentCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalProfileSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalProfileSegmentRequiredOwnerIdRule:
    message: str

    def check(self, item: SeasonalProfileSegment) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalProfileSegmentValidator:
    """Runs every rule of a seasonal profile segment."""

    rules: list[SeasonalProfileSegmentRule]

    def validate(self, item: SeasonalProfileSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalProfileSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalProfileSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_profile_segment_validator() -> SeasonalProfileSegmentValidator:
    return SeasonalProfileSegmentValidator(
        rules=[SeasonalProfileSegmentCodePrefixRule(prefix="ACM"), SeasonalProfileSegmentStartsAtRangeRule(min=3600, max=86400), SeasonalProfileSegmentCodeLengthRule(max_length=3600), SeasonalProfileSegmentRequiredOwnerIdRule(message="seasonal profile segment needs a value")],
    )


class SeasonalProfileSegmentModifier(Protocol):
    """One step of the seasonal profile segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float: ...


@dataclass
class CapSeasonalProfileSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalProfileSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalProfileSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalProfileSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalProfileSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalProfileSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalProfileSegmentEngine:
    """Runs the seasonal profile segment steps in order and keeps a trace of each."""

    steps: list[SeasonalProfileSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalProfileSegment) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[SeasonalProfileSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_profile_segment_engine(flags: Registry) -> SeasonalProfileSegmentEngine:
    return SeasonalProfileSegmentEngine(
        steps=[CapSeasonalProfileSegmentAdjuster(cap=44424.0), FlaggedSeasonalProfileSegmentAdjuster(flags=flags, flag="seasonal-profile-segment-primary", percent=-1.8), PercentSeasonalProfileSegmentAdjuster(percent=-22.4), TieredSeasonalProfileSegmentAdjuster(bounds=[3476.0, 3883.0], rates=[1.14, 1.05]), RoundingSeasonalProfileSegmentAdjuster(step=1.0)],
        trace=[],
        floor=0.6,
        ceiling=29838.4,
    )


@dataclass
class SeasonalProfileSegmentView:
    """How screens and exports show a seasonal profile segment."""

    code: str
    title: str
    pinned_text: str
    starts_at: str
    feature_name: str
    owner_id: str
    channel: str
    capacity: str
    status_label: str


def to_seasonal_profile_segment_view(item: SeasonalProfileSegment) -> SeasonalProfileSegmentView:
    return SeasonalProfileSegmentView(
        code=truncate(item.code, 64),
        title=item.title,
        pinned_text=f"{item.pinned}",
        starts_at=str(item.starts_at),
        feature_name=truncate(item.feature_name, 64),
        owner_id=truncate(item.owner_id, 120),
        channel=item.channel,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_profile_segment_views(items: list[SeasonalProfileSegment]) -> list[SeasonalProfileSegmentView]:
    views: list[SeasonalProfileSegmentView] = []
    for item in items:
        views.append(to_seasonal_profile_segment_view(item))
    return views


def sum_seasonal_profile_segment_view(view: SeasonalProfileSegmentView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_starts_at) + float(parsed_capacity)


def merge_seasonal_profile_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_profile_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-profile-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_profile_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_profile_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85677.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85677.0:
            break
        spent += amount
        accepted += 1
    return accepted
