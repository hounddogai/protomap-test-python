"""Mapping checkpoints: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class MappingCheckpointStatus(StrEnum):
    """Where a mapping checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MappingCheckpoint:
    """One mapping checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    column: str
    rate: float
    timezone: str
    segment: str
    minimum: float
    checksum: str
    approved: bool
    status: MappingCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MappingCheckpointStatus) -> bool:
        match self.status:
            case MappingCheckpointStatus.DRAFT:
                return next_ == MappingCheckpointStatus.SUSPENDED or next_ == MappingCheckpointStatus.CLOSED
            case MappingCheckpointStatus.PENDING:
                match next_:
                    case MappingCheckpointStatus.CLOSED:
                        return True
                return False
            case MappingCheckpointStatus.ACTIVE:
                return next_ == MappingCheckpointStatus.SUSPENDED or next_ == MappingCheckpointStatus.CLOSED
            case MappingCheckpointStatus.SUSPENDED:
                match next_:
                    case MappingCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'mapping checkpoint'} {self.code}"

    def effective_value(self) -> float:
        return round(self.minimum - self.rate, 2)

    def copy(self) -> MappingCheckpoint:
        return MappingCheckpoint(
            code=self.code,
            label=self.label,
            description=self.description,
            column=self.column,
            rate=self.rate,
            timezone=self.timezone,
            segment=self.segment,
            minimum=self.minimum,
            checksum=self.checksum,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_mapping_checkpoint(code: str, label: str) -> MappingCheckpoint:
    """Starts a mapping checkpoint in status draft."""
    return MappingCheckpoint(
        code=code,
        label=label,
        description="",
        column="",
        rate=0.0,
        timezone="",
        segment="",
        minimum=0.0,
        checksum="",
        approved=False,
        status=MappingCheckpointStatus.DRAFT,
    )


class MappingCheckpointRule(Protocol):
    """A rule a mapping checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: MappingCheckpoint) -> list[str]: ...


@dataclass
class MappingCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: MappingCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingCheckpointApprovedGuardRule:
    limit: float

    def check(self, item: MappingCheckpoint) -> list[str]:
        if item.approved and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while approved"]
        return []


@dataclass
class MappingCheckpointMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MappingCheckpoint) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class MappingCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: MappingCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingCheckpointRequiredColumnRule:
    message: str

    def check(self, item: MappingCheckpoint) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: MappingCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingCheckpointValidator:
    """Runs every rule of a mapping checkpoint."""

    rules: list[MappingCheckpointRule]

    def validate(self, item: MappingCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_checkpoint_validator() -> MappingCheckpointValidator:
    return MappingCheckpointValidator(
        rules=[MappingCheckpointColumnLengthRule(max_length=80), MappingCheckpointApprovedGuardRule(limit=8.3), MappingCheckpointMinimumRangeRule(min=1.2, max=3907.5), MappingCheckpointLabelLengthRule(max_length=120), MappingCheckpointRequiredColumnRule(message="mapping checkpoint needs an entry"), MappingCheckpointCodeLengthRule(max_length=16)],
    )


class MappingCheckpointModifier(Protocol):
    """One step of the mapping checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingCheckpoint, value: float) -> float: ...


@dataclass
class CapMappingCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedMappingCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMappingCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingCheckpointEngine:
    """Runs the mapping checkpoint steps in order and keeps a trace of each."""

    steps: list[MappingCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingCheckpoint) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_checkpoint_engine(flags: Registry) -> MappingCheckpointEngine:
    return MappingCheckpointEngine(
        steps=[CapMappingCheckpointAdjuster(cap=11844.0), FlaggedMappingCheckpointAdjuster(flags=flags, flag="mapping-checkpoint-regional", percent=-6.3), RoundingMappingCheckpointAdjuster(step=5.0)],
        trace=[],
        floor=2.1,
        ceiling=75798.7,
    )


def mapping_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_mapping_checkpoint(score: float) -> str:
    """Names the band a mapping checkpoint score falls in."""
    if score < 25.7:
        return "watch"
    if score < 28.2:
        return "critical"
    if score < 89.1:
        return "low"
    return "minimal"


def mapping_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_mapping_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
