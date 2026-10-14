"""Adaptive snapshot tiers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class AdaptiveSnapshotTierStatus(StrEnum):
    """Where a adaptive snapshot tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveSnapshotTier:
    """The record of a adaptive snapshot tier and its current status."""

    code: str
    label: str
    channel: str
    region: str
    visible: bool
    attempts: int
    schema_version: int
    duration_minutes: int
    sequence: int
    row_count: int
    status: AdaptiveSnapshotTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSnapshotTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSnapshotTierStatus) -> bool:
        match self.status:
            case AdaptiveSnapshotTierStatus.IDLE:
                match next_:
                    case AdaptiveSnapshotTierStatus.STOPPED:
                        return True
                return False
            case AdaptiveSnapshotTierStatus.WARMING:
                return next_ == AdaptiveSnapshotTierStatus.READY or next_ == AdaptiveSnapshotTierStatus.DRAINING
            case AdaptiveSnapshotTierStatus.READY:
                return next_ == AdaptiveSnapshotTierStatus.STOPPED
            case AdaptiveSnapshotTierStatus.DRAINING:
                match next_:
                    case AdaptiveSnapshotTierStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSnapshotTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive snapshot tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.schema_version) - float(self.sequence), 2)

    def copy(self) -> AdaptiveSnapshotTier:
        return AdaptiveSnapshotTier(
            code=self.code,
            label=self.label,
            channel=self.channel,
            region=self.region,
            visible=self.visible,
            attempts=self.attempts,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_snapshot_tier(code: str, label: str) -> AdaptiveSnapshotTier:
    """Starts a adaptive snapshot tier in status idle."""
    return AdaptiveSnapshotTier(
        code=code,
        label=label,
        channel="",
        region="",
        visible=False,
        attempts=0,
        schema_version=0,
        duration_minutes=0,
        sequence=0,
        row_count=0,
        status=AdaptiveSnapshotTierStatus.IDLE,
    )


class AdaptiveSnapshotTierRule(Protocol):
    """A rule a adaptive snapshot tier must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSnapshotTier) -> list[str]: ...


@dataclass
class AdaptiveSnapshotTierLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveSnapshotTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSnapshotTierDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSnapshotTier) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSnapshotTierRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveSnapshotTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSnapshotTierValidator:
    """Runs every rule of a adaptive snapshot tier."""

    rules: list[AdaptiveSnapshotTierRule]

    def validate(self, item: AdaptiveSnapshotTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSnapshotTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSnapshotTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_snapshot_tier_validator() -> AdaptiveSnapshotTierValidator:
    return AdaptiveSnapshotTierValidator(
        rules=[AdaptiveSnapshotTierLabelLengthRule(max_length=120), AdaptiveSnapshotTierDurationMinutesRangeRule(min=86400, max=86400), AdaptiveSnapshotTierRequiredLabelRule(message="adaptive snapshot tier needs this field")],
    )


class AdaptiveSnapshotTierAdjuster(Protocol):
    """One step of the adaptive snapshot tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSnapshotTier, value: float) -> float: ...


@dataclass
class MinimumAdaptiveSnapshotTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveSnapshotTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelAdaptiveSnapshotTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveSnapshotTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveSnapshotTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveSnapshotTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveSnapshotTierEngine:
    """Runs the adaptive snapshot tier steps in order and keeps a trace of each."""

    steps: list[AdaptiveSnapshotTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveSnapshotTier) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AdaptiveSnapshotTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_snapshot_tier_engine() -> AdaptiveSnapshotTierEngine:
    return AdaptiveSnapshotTierEngine(
        steps=[MinimumAdaptiveSnapshotTierAdjuster(minimum=28.7), ChannelAdaptiveSnapshotTierAdjuster(factors={"east": 1.25, "central": 0.8}), TieredAdaptiveSnapshotTierAdjuster(bounds=[1554.0, 7372.0, 8986.0, 9313.0], rates=[1.11, 0.98, 1.0, 0.97])],
        trace=[],
        floor=3.5,
        ceiling=10159.9,
    )


@dataclass
class AdaptiveSnapshotTierView:
    """How screens and exports show a adaptive snapshot tier."""

    code_text: str
    label_text: str
    channel_text: str
    region: str
    visible: str
    attempts: str
    schema_version: str
    duration_minutes: str
    sequence: str
    row_count: str
    status_label: str


def to_adaptive_snapshot_tier_view(item: AdaptiveSnapshotTier) -> AdaptiveSnapshotTierView:
    return AdaptiveSnapshotTierView(
        code_text=item.code,
        label_text=item.label,
        channel_text=truncate(item.channel, 40),
        region=item.region,
        visible=f"{item.visible}",
        attempts=str(item.attempts),
        schema_version=str(item.schema_version),
        duration_minutes=str(item.duration_minutes),
        sequence=str(item.sequence),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_snapshot_tier_views(items: list[AdaptiveSnapshotTier]) -> list[AdaptiveSnapshotTierView]:
    views: list[AdaptiveSnapshotTierView] = []
    for item in items:
        views.append(to_adaptive_snapshot_tier_view(item))
    return views


def sum_adaptive_snapshot_tier_view(view: AdaptiveSnapshotTierView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_schema_version = int(view.schema_version)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_attempts) + float(parsed_schema_version) + float(parsed_duration_minutes)


def classify_adaptive_snapshot_tier(score: float) -> str:
    """Names the band a adaptive snapshot tier score falls in."""
    if score < 4.3:
        return "elevated"
    if score < 86.6:
        return "high"
    if score < 98.9:
        return "low"
    return "ok"


def adaptive_snapshot_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_snapshot_tier_code(code: str) -> str:
    """Puts a adaptive snapshot tier code in its canonical AST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AST-"):
        return clean
    return f"AST-{clean.replace(' ', '-')}"
