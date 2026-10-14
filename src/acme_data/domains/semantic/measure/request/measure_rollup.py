"""Measure rollups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.targets.tiered_dimension_target import (
    TieredDimensionTarget,
    tiered_dimension_target_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class MeasureRollupStatus(StrEnum):
    """Where a measure rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureRollup:
    """One measure rollup, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    null_ratio: float
    capacity: int
    status: MeasureRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureRollupStatus) -> bool:
        match self.status:
            case MeasureRollupStatus.DRAFT:
                match next_:
                    case MeasureRollupStatus.PENDING | MeasureRollupStatus.ACTIVE:
                        return True
                return False
            case MeasureRollupStatus.PENDING:
                return next_ == MeasureRollupStatus.ACTIVE or next_ == MeasureRollupStatus.CLOSED
            case MeasureRollupStatus.ACTIVE:
                return next_ == MeasureRollupStatus.SUSPENDED or next_ == MeasureRollupStatus.CLOSED
            case MeasureRollupStatus.SUSPENDED:
                return next_ == MeasureRollupStatus.CLOSED
        return False

    def move_to(self, next_: MeasureRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.capacity) + self.null_ratio, 2)

    def copy(self) -> MeasureRollup:
        return MeasureRollup(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_measure_rollup(code: str, label: str) -> MeasureRollup:
    """Starts a measure rollup in status draft."""
    return MeasureRollup(
        code=code,
        label=label,
        owner_team="",
        null_ratio=0.0,
        capacity=0,
        status=MeasureRollupStatus.DRAFT,
    )


class MeasureRollupRule(Protocol):
    """A rule a measure rollup must pass. Check returns its problems, or none."""

    def check(self, item: MeasureRollup) -> list[str]: ...


@dataclass
class MeasureRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class MeasureRollupRequiredOwnerTeamRule:
    message: str

    def check(self, item: MeasureRollup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureRollupNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: MeasureRollup) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureRollupRequiredLabelRule:
    message: str

    def check(self, item: MeasureRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureRollupCodePrefixRule:
    prefix: str

    def check(self, item: MeasureRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureRollupValidator:
    """Runs every rule of a measure rollup."""

    rules: list[MeasureRollupRule]

    def validate(self, item: MeasureRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_rollup_validator() -> MeasureRollupValidator:
    return MeasureRollupValidator(
        rules=[MeasureRollupAllowedCodeRule(allowed=[]), MeasureRollupRequiredOwnerTeamRule(message="measure rollup needs a value"), MeasureRollupNullRatioRangeRule(min=8.6, max=3552.1), MeasureRollupRequiredLabelRule(message="measure rollup needs an entry"), MeasureRollupCodePrefixRule(prefix="X")],
    )


class MeasureRollupStep(Protocol):
    """One step of the measure rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureRollup, value: float) -> float: ...


@dataclass
class MeasureRollupNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: MeasureRollup, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class PercentMeasureRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedMeasureRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMeasureRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureRollupEngine:
    """Runs the measure rollup steps in order and keeps a trace of each."""

    steps: list[MeasureRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MeasureRollup) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_measure_rollup_engine(flags: Registry) -> MeasureRollupEngine:
    return MeasureRollupEngine(
        steps=[MeasureRollupNullRatioOffsetAdjuster(weight=0.23), PercentMeasureRollupAdjuster(percent=7.5), FlaggedMeasureRollupAdjuster(flags=flags, flag="measure-rollup-scheduled", percent=7.0), CapMeasureRollupAdjuster(cap=36548.0)],
        trace=[],
        floor=2.5,
        ceiling=74352.2,
    )


@dataclass
class MeasureRollupView:
    """How screens and exports show a measure rollup."""

    code: str
    label: str
    owner_team: str
    null_ratio: str
    capacity: str
    status_label: str


def to_measure_rollup_view(item: MeasureRollup) -> MeasureRollupView:
    return MeasureRollupView(
        code=item.code,
        label=item.label,
        owner_team=item.owner_team,
        null_ratio=format(item.null_ratio, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_measure_rollup_views(items: list[MeasureRollup]) -> list[MeasureRollupView]:
    views: list[MeasureRollupView] = []
    for item in items:
        views.append(to_measure_rollup_view(item))
    return views


def sum_measure_rollup_view(view: MeasureRollupView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_capacity = int(view.capacity)
    return parsed_null_ratio + float(parsed_capacity)


def measure_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_measure_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_dimension_targets_for_rollup(items: list[TieredDimensionTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_measure_rollups_from_target(items: list[TieredDimensionTarget]) -> list[MeasureRollup]:
    out: list[MeasureRollup] = []
    for item in items:
        derived = new_measure_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_measure_rollup(item: MeasureRollup) -> str:
    return tiered_dimension_target_bucket(item.effective_exposure())
