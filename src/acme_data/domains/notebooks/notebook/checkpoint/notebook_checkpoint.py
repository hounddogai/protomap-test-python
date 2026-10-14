"""Notebook checkpoints: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.audit.schedule_audit import schedule_audit_weight
from acme_data.domains.notebooks.schedule.audit.schedule_plan import SchedulePlan
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class NotebookCheckpointStatus(StrEnum):
    """Where a notebook checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookCheckpoint:
    """A notebook checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    starts_at: int
    sequence: int
    bytes_scanned: int
    discount: float
    cost: float
    amount: float
    status: NotebookCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookCheckpointStatus) -> bool:
        match self.status:
            case NotebookCheckpointStatus.PROPOSED:
                return next_ == NotebookCheckpointStatus.APPROVED
            case NotebookCheckpointStatus.APPROVED:
                match next_:
                    case NotebookCheckpointStatus.REJECTED | NotebookCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case NotebookCheckpointStatus.REJECTED:
                match next_:
                    case NotebookCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'notebook checkpoint'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) - self.amount, 2)

    def copy(self) -> NotebookCheckpoint:
        return NotebookCheckpoint(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            cost=self.cost,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_checkpoint(code: str, label: str) -> NotebookCheckpoint:
    """Starts a notebook checkpoint in status proposed."""
    return NotebookCheckpoint(
        code=code,
        label=label,
        accuracy=0.0,
        starts_at=0,
        sequence=0,
        bytes_scanned=0,
        discount=0.0,
        cost=0.0,
        amount=0.0,
        status=NotebookCheckpointStatus.PROPOSED,
    )


class NotebookCheckpointRule(Protocol):
    """A rule a notebook checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: NotebookCheckpoint) -> list[str]: ...


@dataclass
class NotebookCheckpointRequiredCodeRule:
    message: str

    def check(self, item: NotebookCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookCheckpointStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookCheckpoint) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class NotebookCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: NotebookCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookCheckpointValidator:
    """Runs every rule of a notebook checkpoint."""

    rules: list[NotebookCheckpointRule]

    def validate(self, item: NotebookCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_checkpoint_validator() -> NotebookCheckpointValidator:
    return NotebookCheckpointValidator(
        rules=[NotebookCheckpointRequiredCodeRule(message="notebook checkpoint needs an entry"), NotebookCheckpointStartsAtRangeRule(min=120, max=255), NotebookCheckpointAllowedCodeRule(allowed=["rolling", "fallback"]), NotebookCheckpointCodeLengthRule(max_length=32)],
    )


class NotebookCheckpointFactor(Protocol):
    """One step of the notebook checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookCheckpoint, value: float) -> float: ...


@dataclass
class NotebookCheckpointSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: NotebookCheckpoint, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapNotebookCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredNotebookCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedNotebookCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelNotebookCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: NotebookCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookCheckpointEngine:
    """Runs the notebook checkpoint steps in order and keeps a trace of each."""

    steps: list[NotebookCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookCheckpoint) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_checkpoint_engine(flags: Registry) -> NotebookCheckpointEngine:
    return NotebookCheckpointEngine(
        steps=[NotebookCheckpointSequenceOffsetAdjuster(weight=1.95), CapNotebookCheckpointAdjuster(cap=42274.0), TieredNotebookCheckpointAdjuster(bounds=[6606.0, 9522.0, 9608.0], rates=[1.14, 0.96, 1.17]), FlaggedNotebookCheckpointAdjuster(flags=flags, flag="notebook-checkpoint-rolling", percent=-6.3), LabelNotebookCheckpointAdjuster(factors={"central": 0.89, "north": 0.99})],
        trace=[],
        floor=2.1,
        ceiling=66507.4,
    )


def notebook_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def notebook_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34682.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34682.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_notebook_checkpoint(score: float) -> str:
    """Names the band a notebook checkpoint score falls in."""
    if score < 76.7:
        return "high"
    if score < 80.5:
        return "minimal"
    if score < 93.3:
        return "medium"
    if score < 96.7:
        return "critical"
    return "elevated"


def summarize_schedule_plans_for_checkpoint(items: list[SchedulePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_notebook_checkpoints_from_plan(items: list[SchedulePlan]) -> list[NotebookCheckpoint]:
    out: list[NotebookCheckpoint] = []
    for item in items:
        derived = new_notebook_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_notebook_checkpoint(item: NotebookCheckpoint) -> float:
    return schedule_audit_weight(2, True)
