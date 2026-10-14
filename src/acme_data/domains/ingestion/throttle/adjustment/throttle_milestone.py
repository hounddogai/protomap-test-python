"""Throttle milestones: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.group.pending_cursor_batch import (
    PendingCursorBatch,
    classify_pending_cursor_batch,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleMilestoneStatus(StrEnum):
    """Where a throttle milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleMilestone:
    """A throttle milestone as the throttle team keeps it."""

    code: str
    name: str
    revision: int
    retries: int
    maximum: float
    status: ThrottleMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleMilestoneStatus) -> bool:
        match self.status:
            case ThrottleMilestoneStatus.NEW:
                return next_ == ThrottleMilestoneStatus.DONE
            case ThrottleMilestoneStatus.QUEUED:
                match next_:
                    case ThrottleMilestoneStatus.DONE:
                        return True
                return False
            case ThrottleMilestoneStatus.RUNNING:
                return next_ == ThrottleMilestoneStatus.DONE or next_ == ThrottleMilestoneStatus.FAILED
            case ThrottleMilestoneStatus.DONE:
                return next_ == ThrottleMilestoneStatus.FAILED
        return False

    def move_to(self, next_: ThrottleMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.revision) - float(self.retries), 2)

    def copy(self) -> ThrottleMilestone:
        return ThrottleMilestone(
            code=self.code,
            name=self.name,
            revision=self.revision,
            retries=self.retries,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_milestone(code: str, name: str) -> ThrottleMilestone:
    """Starts a throttle milestone in status new."""
    return ThrottleMilestone(
        code=code,
        name=name,
        revision=0,
        retries=0,
        maximum=0.0,
        status=ThrottleMilestoneStatus.NEW,
    )


class ThrottleMilestoneRule(Protocol):
    """A rule a throttle milestone must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleMilestone) -> list[str]: ...


@dataclass
class ThrottleMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ThrottleMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleMilestone) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ThrottleMilestoneValidator:
    """Runs every rule of a throttle milestone."""

    rules: list[ThrottleMilestoneRule]

    def validate(self, item: ThrottleMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_milestone_validator() -> ThrottleMilestoneValidator:
    return ThrottleMilestoneValidator(
        rules=[ThrottleMilestoneAllowedCodeRule(allowed=["pending", "tiered"]), ThrottleMilestoneCodePrefixRule(prefix="REF"), ThrottleMilestoneRetriesRangeRule(min=255, max=1000)],
    )


@dataclass
class ThrottleMilestoneView:
    """How screens and exports show a throttle milestone."""

    code_text: str
    name: str
    revision: str
    retries_text: str
    maximum: str
    status_label: str


def to_throttle_milestone_view(item: ThrottleMilestone) -> ThrottleMilestoneView:
    return ThrottleMilestoneView(
        code_text=item.code,
        name=item.name,
        revision=str(item.revision),
        retries_text=str(item.retries),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_milestone_views(items: list[ThrottleMilestone]) -> list[ThrottleMilestoneView]:
    views: list[ThrottleMilestoneView] = []
    for item in items:
        views.append(to_throttle_milestone_view(item))
    return views


def sum_throttle_milestone_view(view: ThrottleMilestoneView) -> float:
    parsed_revision = int(view.revision)
    parsed_retries = int(view.retries_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_revision) + float(parsed_retries) + parsed_maximum


def probe_throttle_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_cursor_batches_for_milestone(items: list[PendingCursorBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_throttle_milestones_from_batch(items: list[PendingCursorBatch]) -> list[ThrottleMilestone]:
    out: list[ThrottleMilestone] = []
    for item in items:
        derived = new_throttle_milestone(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_throttle_milestone(item: ThrottleMilestone) -> str:
    return classify_pending_cursor_batch(item.net_value())
