"""Shadow segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowSegmentStatus(StrEnum):
    """Where a shadow segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowSegment:
    """One shadow segment, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    tags: list[str]
    partition: str
    floor_value: float
    minimum: float
    capacity: int
    ends_at: int
    schema_version: int
    drift: float
    status: ShadowSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowSegmentStatus) -> bool:
        match self.status:
            case ShadowSegmentStatus.NEW:
                return next_ == ShadowSegmentStatus.DONE
            case ShadowSegmentStatus.QUEUED:
                return next_ == ShadowSegmentStatus.DONE
            case ShadowSegmentStatus.RUNNING:
                return next_ == ShadowSegmentStatus.FAILED
            case ShadowSegmentStatus.DONE:
                return next_ == ShadowSegmentStatus.FAILED
        return False

    def move_to(self, next_: ShadowSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.capacity), 2)

    def copy(self) -> ShadowSegment:
        return ShadowSegment(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            tags=self.tags,
            partition=self.partition,
            floor_value=self.floor_value,
            minimum=self.minimum,
            capacity=self.capacity,
            ends_at=self.ends_at,
            schema_version=self.schema_version,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_shadow_segment(code: str, label: str) -> ShadowSegment:
    """Starts a shadow segment in status new."""
    return ShadowSegment(
        code=code,
        label=label,
        owner_team="",
        tags=[],
        partition="",
        floor_value=0.0,
        minimum=0.0,
        capacity=0,
        ends_at=0,
        schema_version=0,
        drift=0.0,
        status=ShadowSegmentStatus.NEW,
    )


class ShadowSegmentRule(Protocol):
    """A rule a shadow segment must pass. Check returns its problems, or none."""

    def check(self, item: ShadowSegment) -> list[str]: ...


@dataclass
class ShadowSegmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ShadowSegment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ShadowSegmentAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ShadowSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is missing"]
        return []


@dataclass
class ShadowSegmentLabelLengthRule:
    max_length: int

    def check(self, item: ShadowSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSegmentOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ShadowSegment) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSegmentPartitionLengthRule:
    max_length: int

    def check(self, item: ShadowSegment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSegmentValidator:
    """Runs every rule of a shadow segment."""

    rules: list[ShadowSegmentRule]

    def validate(self, item: ShadowSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_segment_validator() -> ShadowSegmentValidator:
    return ShadowSegmentValidator(
        rules=[ShadowSegmentFloorValueRangeRule(min=6.1, max=4697.5), ShadowSegmentAllowedPartitionRule(allowed=[]), ShadowSegmentLabelLengthRule(max_length=86400), ShadowSegmentOwnerTeamLengthRule(max_length=64), ShadowSegmentPartitionLengthRule(max_length=3600)],
    )


class ShadowSegmentAdjuster(Protocol):
    """One step of the shadow segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowSegment, value: float) -> float: ...


@dataclass
class TieredShadowSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamShadowSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ShadowSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingShadowSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowSegmentEngine:
    """Runs the shadow segment steps in order and keeps a trace of each."""

    steps: list[ShadowSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowSegment) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ShadowSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_segment_engine() -> ShadowSegmentEngine:
    return ShadowSegmentEngine(
        steps=[TieredShadowSegmentAdjuster(bounds=[789.0, 3584.0, 4604.0], rates=[0.86, 0.92, 0.83]), OwnerTeamShadowSegmentAdjuster(factors={"west": 0.89, "east": 1.27, "south": 1.1}), RoundingShadowSegmentAdjuster(step=1.0)],
        trace=[],
        floor=0.4,
        ceiling=69674.7,
    )


@dataclass
class ShadowSegmentView:
    """How screens and exports show a shadow segment."""

    code: str
    label: str
    owner_team_text: str
    partition_text: str
    floor_value_text: str
    minimum_text: str
    capacity: str
    ends_at_text: str
    schema_version_text: str
    drift_text: str
    status_label: str


def to_shadow_segment_view(item: ShadowSegment) -> ShadowSegmentView:
    return ShadowSegmentView(
        code=item.code,
        label=item.label,
        owner_team_text=item.owner_team,
        partition_text=truncate(item.partition, 120),
        floor_value_text=format(item.floor_value, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        capacity=str(item.capacity),
        ends_at_text=str(item.ends_at),
        schema_version_text=str(item.schema_version),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_segment_views(items: list[ShadowSegment]) -> list[ShadowSegmentView]:
    views: list[ShadowSegmentView] = []
    for item in items:
        views.append(to_shadow_segment_view(item))
    return views


def sum_shadow_segment_view(view: ShadowSegmentView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_minimum = float(view.minimum_text)
    parsed_capacity = int(view.capacity)
    return parsed_floor_value + parsed_minimum + float(parsed_capacity)


def probe_shadow_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def shadow_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_shadow_segment_code(code: str) -> str:
    """Puts a shadow segment code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def shadow_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
