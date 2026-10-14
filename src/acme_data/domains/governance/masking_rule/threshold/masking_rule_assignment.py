"""Masking rule assignments: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class MaskingRuleAssignmentStatus(StrEnum):
    """Where a masking rule assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MaskingRuleAssignment:
    """One masking rule assignment, with what the planners need to act on it."""

    code: str
    title: str
    active: bool
    duration_minutes: int
    row_count: int
    status: MaskingRuleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleAssignmentStatus) -> bool:
        match self.status:
            case MaskingRuleAssignmentStatus.OPEN:
                return next_ == MaskingRuleAssignmentStatus.IN_REVIEW or next_ == MaskingRuleAssignmentStatus.RESOLVED
            case MaskingRuleAssignmentStatus.IN_REVIEW:
                return next_ == MaskingRuleAssignmentStatus.REOPENED or next_ == MaskingRuleAssignmentStatus.ARCHIVED
            case MaskingRuleAssignmentStatus.RESOLVED:
                match next_:
                    case MaskingRuleAssignmentStatus.REOPENED | MaskingRuleAssignmentStatus.ARCHIVED:
                        return True
                return False
            case MaskingRuleAssignmentStatus.REOPENED:
                return next_ == MaskingRuleAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: MaskingRuleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.row_count) - float(self.duration_minutes), 2)

    def copy(self) -> MaskingRuleAssignment:
        return MaskingRuleAssignment(
            code=self.code,
            title=self.title,
            active=self.active,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_masking_rule_assignment(code: str, title: str) -> MaskingRuleAssignment:
    """Starts a masking rule assignment in status open."""
    return MaskingRuleAssignment(
        code=code,
        title=title,
        active=False,
        duration_minutes=0,
        row_count=0,
        status=MaskingRuleAssignmentStatus.OPEN,
    )


class MaskingRuleAssignmentModifier(Protocol):
    """One step of the masking rule assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleAssignment, value: float) -> float: ...


@dataclass
class CapMaskingRuleAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMaskingRuleAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMaskingRuleAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMaskingRuleAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleAssignmentEngine:
    """Runs the masking rule assignment steps in order and keeps a trace of each."""

    steps: list[MaskingRuleAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleAssignment) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_assignment_engine(flags: Registry) -> MaskingRuleAssignmentEngine:
    return MaskingRuleAssignmentEngine(
        steps=[CapMaskingRuleAssignmentAdjuster(cap=13334.0), RoundingMaskingRuleAssignmentAdjuster(step=0.5), MinimumMaskingRuleAssignmentAdjuster(minimum=35.9), FlaggedMaskingRuleAssignmentAdjuster(flags=flags, flag="masking-rule-assignment-batched", percent=4.8)],
        trace=[],
        floor=4.3,
        ceiling=15751.3,
    )


def masking_rule_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def masking_rule_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30248.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30248.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_masking_rule_assignment(score: float) -> str:
    """Names the band a masking rule assignment score falls in."""
    if score < 65.6:
        return "high"
    if score < 93.2:
        return "elevated"
    return "ok"


def masking_rule_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
