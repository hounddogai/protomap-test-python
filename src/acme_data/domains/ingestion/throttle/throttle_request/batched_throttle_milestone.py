"""Batched throttle milestones: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class BatchedThrottleMilestoneStatus(StrEnum):
    """Where a batched throttle milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedThrottleMilestone:
    """The record of a batched throttle milestone and its current status."""

    code: str
    title: str
    description: str
    dataset_id: str
    ends_at: int
    starts_at: int
    sequence: int
    status: BatchedThrottleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedThrottleMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedThrottleMilestoneStatus) -> bool:
        match self.status:
            case BatchedThrottleMilestoneStatus.PLANNED:
                match next_:
                    case BatchedThrottleMilestoneStatus.COMPLETED:
                        return True
                return False
            case BatchedThrottleMilestoneStatus.SCHEDULED:
                return next_ == BatchedThrottleMilestoneStatus.CANCELLED
            case BatchedThrottleMilestoneStatus.IN_PROGRESS:
                match next_:
                    case BatchedThrottleMilestoneStatus.COMPLETED:
                        return True
                return False
            case BatchedThrottleMilestoneStatus.COMPLETED:
                match next_:
                    case BatchedThrottleMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedThrottleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched throttle milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'batched throttle milestone'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.starts_at) * float(self.sequence), 2)

    def copy(self) -> BatchedThrottleMilestone:
        return BatchedThrottleMilestone(
            code=self.code,
            title=self.title,
            description=self.description,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            starts_at=self.starts_at,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_throttle_milestone(code: str, title: str) -> BatchedThrottleMilestone:
    """Starts a batched throttle milestone in status planned."""
    return BatchedThrottleMilestone(
        code=code,
        title=title,
        description="",
        dataset_id="",
        ends_at=0,
        starts_at=0,
        sequence=0,
        status=BatchedThrottleMilestoneStatus.PLANNED,
    )


class BatchedThrottleMilestoneRule(Protocol):
    """A rule a batched throttle milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedThrottleMilestone) -> list[str]: ...


@dataclass
class BatchedThrottleMilestoneSequenceRangeRule:
    min: int
    max: int

    def check(self, item: BatchedThrottleMilestone) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedThrottleMilestoneRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedThrottleMilestone) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedThrottleMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: BatchedThrottleMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedThrottleMilestoneValidator:
    """Runs every rule of a batched throttle milestone."""

    rules: list[BatchedThrottleMilestoneRule]

    def validate(self, item: BatchedThrottleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedThrottleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedThrottleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_throttle_milestone_validator() -> BatchedThrottleMilestoneValidator:
    return BatchedThrottleMilestoneValidator(
        rules=[BatchedThrottleMilestoneSequenceRangeRule(min=16, max=32), BatchedThrottleMilestoneRequiredDatasetIdRule(message="batched throttle milestone needs this field"), BatchedThrottleMilestoneCodePrefixRule(prefix="X")],
    )


@dataclass
class BatchedThrottleMilestoneView:
    """How screens and exports show a batched throttle milestone."""

    code: str
    title: str
    description: str
    dataset_id_text: str
    ends_at: str
    starts_at: str
    sequence: str
    status_label: str


def to_batched_throttle_milestone_view(item: BatchedThrottleMilestone) -> BatchedThrottleMilestoneView:
    return BatchedThrottleMilestoneView(
        code=item.code,
        title=truncate(item.title, 64),
        description=truncate(item.description, 64),
        dataset_id_text=item.dataset_id,
        ends_at=str(item.ends_at),
        starts_at=str(item.starts_at),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_batched_throttle_milestone_views(
    items: list[BatchedThrottleMilestone],
) -> list[BatchedThrottleMilestoneView]:
    views: list[BatchedThrottleMilestoneView] = []
    for item in items:
        views.append(to_batched_throttle_milestone_view(item))
    return views


def sum_batched_throttle_milestone_view(view: BatchedThrottleMilestoneView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    parsed_sequence = int(view.sequence)
    return float(parsed_ends_at) + float(parsed_starts_at) + float(parsed_sequence)


def merge_batched_throttle_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_throttle_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
