"""Strict measure targets: the record, its policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictMeasureTargetStatus(StrEnum):
    """Where a strict measure target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictMeasureTarget:
    """A strict measure target. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    priority: int
    sample_rate: float
    attempts: int
    null_ratio: float
    dataset_id: str
    starts_at: int
    feature_name: str
    pinned: bool
    status: StrictMeasureTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMeasureTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictMeasureTargetStatus) -> bool:
        match self.status:
            case StrictMeasureTargetStatus.OPEN:
                match next_:
                    case StrictMeasureTargetStatus.IN_REVIEW | StrictMeasureTargetStatus.RESOLVED:
                        return True
                return False
            case StrictMeasureTargetStatus.IN_REVIEW:
                match next_:
                    case StrictMeasureTargetStatus.ARCHIVED:
                        return True
                return False
            case StrictMeasureTargetStatus.RESOLVED:
                return next_ == StrictMeasureTargetStatus.ARCHIVED
            case StrictMeasureTargetStatus.REOPENED:
                return next_ == StrictMeasureTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictMeasureTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict measure target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.maximum * float(self.starts_at), 2)

    def copy(self) -> StrictMeasureTarget:
        return StrictMeasureTarget(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            priority=self.priority,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            null_ratio=self.null_ratio,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            feature_name=self.feature_name,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_measure_target(code: str, title: str) -> StrictMeasureTarget:
    """Starts a strict measure target in status open."""
    return StrictMeasureTarget(
        code=code,
        title=title,
        maximum=0.0,
        priority=0,
        sample_rate=0.0,
        attempts=0,
        null_ratio=0.0,
        dataset_id="",
        starts_at=0,
        feature_name="",
        pinned=False,
        status=StrictMeasureTargetStatus.OPEN,
    )


def strict_measure_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_strict_measure_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_measure_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-measure-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
