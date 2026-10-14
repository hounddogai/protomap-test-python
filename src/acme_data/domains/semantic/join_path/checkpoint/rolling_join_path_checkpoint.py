"""Rolling join path checkpoints: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.assignment.scheduled_dimension_review import (
    ScheduledDimensionReview,
    scheduled_dimension_review_bucket,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollingJoinPathCheckpointStatus(StrEnum):
    """Where a rolling join path checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingJoinPathCheckpoint:
    """One rolling join path checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    ceiling: float
    row_count: int
    updated_at: int
    label: str
    feature_name: str
    locale: str
    partition: str
    status: RollingJoinPathCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingJoinPathCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingJoinPathCheckpointStatus) -> bool:
        match self.status:
            case RollingJoinPathCheckpointStatus.REQUESTED:
                match next_:
                    case RollingJoinPathCheckpointStatus.EXPIRED:
                        return True
                return False
            case RollingJoinPathCheckpointStatus.GRANTED:
                match next_:
                    case RollingJoinPathCheckpointStatus.EXPIRED:
                        return True
                return False
            case RollingJoinPathCheckpointStatus.REVOKED:
                match next_:
                    case RollingJoinPathCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingJoinPathCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling join path checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.ceiling * float(self.updated_at), 2)

    def copy(self) -> RollingJoinPathCheckpoint:
        return RollingJoinPathCheckpoint(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            row_count=self.row_count,
            updated_at=self.updated_at,
            label=self.label,
            feature_name=self.feature_name,
            locale=self.locale,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_join_path_checkpoint(code: str, name: str) -> RollingJoinPathCheckpoint:
    """Starts a rolling join path checkpoint in status requested."""
    return RollingJoinPathCheckpoint(
        code=code,
        name=name,
        external_ref="",
        ceiling=0.0,
        row_count=0,
        updated_at=0,
        label="",
        feature_name="",
        locale="",
        partition="",
        status=RollingJoinPathCheckpointStatus.REQUESTED,
    )


class RollingJoinPathCheckpointRule(Protocol):
    """A rule a rolling join path checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]: ...


@dataclass
class RollingJoinPathCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingJoinPathCheckpointUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingJoinPathCheckpointRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RollingJoinPathCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingJoinPathCheckpointRequiredLabelRule:
    message: str

    def check(self, item: RollingJoinPathCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingJoinPathCheckpointValidator:
    """Runs every rule of a rolling join path checkpoint."""

    rules: list[RollingJoinPathCheckpointRule]

    def validate(self, item: RollingJoinPathCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingJoinPathCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingJoinPathCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_join_path_checkpoint_validator() -> RollingJoinPathCheckpointValidator:
    return RollingJoinPathCheckpointValidator(
        rules=[RollingJoinPathCheckpointCodeLengthRule(max_length=86400), RollingJoinPathCheckpointUpdatedAtRangeRule(min=80, max=86400), RollingJoinPathCheckpointRowCountRangeRule(min=32, max=1000), RollingJoinPathCheckpointCodePrefixRule(prefix="REF"), RollingJoinPathCheckpointRequiredLabelRule(message="rolling join path checkpoint needs this field")],
    )


def rolling_join_path_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_rolling_join_path_checkpoint_code(code: str) -> str:
    """Puts a rolling join path checkpoint code in its canonical RJPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RJPC-"):
        return clean
    return f"RJPC-{clean.replace(' ', '-')}"


def summarize_scheduled_dimension_reviews_for_checkpoint(items: list[ScheduledDimensionReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_join_path_checkpoints_from_review(
    items: list[ScheduledDimensionReview],
) -> list[RollingJoinPathCheckpoint]:
    out: list[RollingJoinPathCheckpoint] = []
    for item in items:
        derived = new_rolling_join_path_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_rolling_join_path_checkpoint(item: RollingJoinPathCheckpoint) -> str:
    return scheduled_dimension_review_bucket(item.net_volume())
