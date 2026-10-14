"""Pending snapshot assignments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class PendingSnapshotAssignmentStatus(StrEnum):
    """Where a pending snapshot assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingSnapshotAssignment:
    """A pending snapshot assignment. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    budget: float
    window_days: int
    region: str
    status: PendingSnapshotAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotAssignmentStatus) -> bool:
        match self.status:
            case PendingSnapshotAssignmentStatus.REQUESTED:
                return next_ == PendingSnapshotAssignmentStatus.GRANTED
            case PendingSnapshotAssignmentStatus.GRANTED:
                match next_:
                    case PendingSnapshotAssignmentStatus.REVOKED | PendingSnapshotAssignmentStatus.EXPIRED:
                        return True
                return False
            case PendingSnapshotAssignmentStatus.REVOKED:
                match next_:
                    case PendingSnapshotAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingSnapshotAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.budget * float(self.window_days), 2)

    def copy(self) -> PendingSnapshotAssignment:
        return PendingSnapshotAssignment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            budget=self.budget,
            window_days=self.window_days,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_snapshot_assignment(code: str, title: str) -> PendingSnapshotAssignment:
    """Starts a pending snapshot assignment in status requested."""
    return PendingSnapshotAssignment(
        code=code,
        title=title,
        rate=0.0,
        budget=0.0,
        window_days=0,
        region="",
        status=PendingSnapshotAssignmentStatus.REQUESTED,
    )


class PendingSnapshotAssignmentRule(Protocol):
    """A rule a pending snapshot assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingSnapshotAssignment) -> list[str]: ...


@dataclass
class PendingSnapshotAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PendingSnapshotAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingSnapshotAssignmentRequiredTitleRule:
    message: str

    def check(self, item: PendingSnapshotAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSnapshotAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotAssignmentRegionLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotAssignment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingSnapshotAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class PendingSnapshotAssignmentValidator:
    """Runs every rule of a pending snapshot assignment."""

    rules: list[PendingSnapshotAssignmentRule]

    def validate(self, item: PendingSnapshotAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingSnapshotAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSnapshotAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_snapshot_assignment_validator() -> PendingSnapshotAssignmentValidator:
    return PendingSnapshotAssignmentValidator(
        rules=[PendingSnapshotAssignmentCodePrefixRule(prefix="OPS"), PendingSnapshotAssignmentRequiredTitleRule(message="pending snapshot assignment needs a value"), PendingSnapshotAssignmentCodeLengthRule(max_length=80), PendingSnapshotAssignmentRegionLengthRule(max_length=120), PendingSnapshotAssignmentAllowedTitleRule(allowed=["primary", "weighted"])],
    )


class PendingSnapshotAssignmentStep(Protocol):
    """One step of the pending snapshot assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotAssignment, value: float) -> float: ...


@dataclass
class PercentPendingSnapshotAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingSnapshotAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingSnapshotAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSnapshotAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingSnapshotAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingSnapshotAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingSnapshotAssignmentEngine:
    """Runs the pending snapshot assignment steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingSnapshotAssignment) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingSnapshotAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_snapshot_assignment_engine() -> PendingSnapshotAssignmentEngine:
    return PendingSnapshotAssignmentEngine(
        steps=[PercentPendingSnapshotAssignmentAdjuster(percent=19.3), CapPendingSnapshotAssignmentAdjuster(cap=7451.0), TieredPendingSnapshotAssignmentAdjuster(bounds=[3202.0, 7884.0], rates=[0.86, 1.19])],
        trace=[],
        floor=0.9,
        ceiling=76148.7,
    )


def pending_snapshot_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7783.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7783.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_snapshot_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_snapshot_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
