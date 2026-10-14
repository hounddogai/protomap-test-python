"""Capped parameter checkpoints: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.template.export_milestone import export_milestone_bucket
from acme_data.domains.notebooks.export_item.template.export_variance import ExportVariance
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CappedParameterCheckpointStatus(StrEnum):
    """Where a capped parameter checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedParameterCheckpoint:
    """One capped parameter checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    duration_minutes: int
    visible: bool
    updated_at: int
    archived: bool
    floor_value: float
    ratio: float
    status: CappedParameterCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedParameterCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedParameterCheckpointStatus) -> bool:
        match self.status:
            case CappedParameterCheckpointStatus.REQUESTED:
                return next_ == CappedParameterCheckpointStatus.GRANTED or next_ == CappedParameterCheckpointStatus.EXPIRED
            case CappedParameterCheckpointStatus.GRANTED:
                return next_ == CappedParameterCheckpointStatus.REVOKED
            case CappedParameterCheckpointStatus.REVOKED:
                match next_:
                    case CappedParameterCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedParameterCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped parameter checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'capped parameter checkpoint'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ratio * float(self.duration_minutes), 2)

    def copy(self) -> CappedParameterCheckpoint:
        return CappedParameterCheckpoint(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            updated_at=self.updated_at,
            archived=self.archived,
            floor_value=self.floor_value,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_parameter_checkpoint(code: str, name: str) -> CappedParameterCheckpoint:
    """Starts a capped parameter checkpoint in status requested."""
    return CappedParameterCheckpoint(
        code=code,
        name=name,
        duration_minutes=0,
        visible=False,
        updated_at=0,
        archived=False,
        floor_value=0.0,
        ratio=0.0,
        status=CappedParameterCheckpointStatus.REQUESTED,
    )


class CappedParameterCheckpointRule(Protocol):
    """A rule a capped parameter checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedParameterCheckpoint) -> list[str]: ...


@dataclass
class CappedParameterCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedParameterCheckpointNameLengthRule:
    max_length: int

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedParameterCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedParameterCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedParameterCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedParameterCheckpointFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedParameterCheckpoint) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class CappedParameterCheckpointValidator:
    """Runs every rule of a capped parameter checkpoint."""

    rules: list[CappedParameterCheckpointRule]

    def validate(self, item: CappedParameterCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedParameterCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedParameterCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_parameter_checkpoint_validator() -> CappedParameterCheckpointValidator:
    return CappedParameterCheckpointValidator(
        rules=[CappedParameterCheckpointRequiredCodeRule(message="capped parameter checkpoint needs this field"), CappedParameterCheckpointNameLengthRule(max_length=32), CappedParameterCheckpointCodePrefixRule(prefix="Q"), CappedParameterCheckpointCodeLengthRule(max_length=255), CappedParameterCheckpointDurationMinutesRangeRule(min=32, max=1000), CappedParameterCheckpointFloorValueRangeRule(min=5.7, max=3068.2)],
    )


class CappedParameterCheckpointAdjuster(Protocol):
    """One step of the capped parameter checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedParameterCheckpoint, value: float) -> float: ...


@dataclass
class MinimumCappedParameterCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedParameterCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedParameterCheckpointDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CappedParameterCheckpoint, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class FlaggedCappedParameterCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedParameterCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedParameterCheckpointEngine:
    """Runs the capped parameter checkpoint steps in order and keeps a trace of each."""

    steps: list[CappedParameterCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedParameterCheckpoint) -> float:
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

    def evaluate_all(self, items: list[CappedParameterCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_parameter_checkpoint_engine(flags: Registry) -> CappedParameterCheckpointEngine:
    return CappedParameterCheckpointEngine(
        steps=[MinimumCappedParameterCheckpointAdjuster(minimum=14.9), CappedParameterCheckpointDurationMinutesOffsetAdjuster(weight=0.92), FlaggedCappedParameterCheckpointAdjuster(flags=flags, flag="capped-parameter-checkpoint-fallback", percent=0.2)],
        trace=[],
        floor=2.3,
        ceiling=60273.1,
    )


def classify_capped_parameter_checkpoint(score: float) -> str:
    """Names the band a capped parameter checkpoint score falls in."""
    if score < 10.8:
        return "high"
    if score < 19.3:
        return "low"
    if score < 39.7:
        return "critical"
    if score < 76.8:
        return "elevated"
    return "medium"


def capped_parameter_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_export_variances_for_checkpoint(items: list[ExportVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_capped_parameter_checkpoints_from_variance(
    items: list[ExportVariance],
) -> list[CappedParameterCheckpoint]:
    out: list[CappedParameterCheckpoint] = []
    for item in items:
        derived = new_capped_parameter_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_capped_parameter_checkpoint(item: CappedParameterCheckpoint) -> str:
    return export_milestone_bucket(item.projected_volume())
