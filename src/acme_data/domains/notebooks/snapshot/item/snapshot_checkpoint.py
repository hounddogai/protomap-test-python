"""Snapshot checkpoints: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotCheckpointStatus(StrEnum):
    """Where a snapshot checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotCheckpoint:
    """One snapshot checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    floor_value: float
    summary: str
    duration_minutes: int
    amount: float
    starts_at: int
    quantity: int
    status: SnapshotCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotCheckpointStatus) -> bool:
        match self.status:
            case SnapshotCheckpointStatus.REQUESTED:
                return next_ == SnapshotCheckpointStatus.GRANTED
            case SnapshotCheckpointStatus.GRANTED:
                return next_ == SnapshotCheckpointStatus.REVOKED or next_ == SnapshotCheckpointStatus.EXPIRED
            case SnapshotCheckpointStatus.REVOKED:
                match next_:
                    case SnapshotCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'snapshot checkpoint'} {self.code}"

    def effective_total(self) -> float:
        return round(self.floor_value * self.amount, 2)

    def copy(self) -> SnapshotCheckpoint:
        return SnapshotCheckpoint(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            summary=self.summary,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            starts_at=self.starts_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_checkpoint(code: str, name: str) -> SnapshotCheckpoint:
    """Starts a snapshot checkpoint in status requested."""
    return SnapshotCheckpoint(
        code=code,
        name=name,
        floor_value=0.0,
        summary="",
        duration_minutes=0,
        amount=0.0,
        starts_at=0,
        quantity=0,
        status=SnapshotCheckpointStatus.REQUESTED,
    )


class SnapshotCheckpointRule(Protocol):
    """A rule a snapshot checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotCheckpoint) -> list[str]: ...


@dataclass
class SnapshotCheckpointNameLengthRule:
    max_length: int

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class SnapshotCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class SnapshotCheckpointAmountRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotCheckpointRequiredNameRule:
    message: str

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotCheckpointStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotCheckpoint) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SnapshotCheckpointValidator:
    """Runs every rule of a snapshot checkpoint."""

    rules: list[SnapshotCheckpointRule]

    def validate(self, item: SnapshotCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_checkpoint_validator() -> SnapshotCheckpointValidator:
    return SnapshotCheckpointValidator(
        rules=[SnapshotCheckpointNameLengthRule(max_length=64), SnapshotCheckpointAllowedNameRule(allowed=["seasonal"]), SnapshotCheckpointDurationMinutesRangeRule(min=120, max=1000), SnapshotCheckpointAmountRangeRule(min=7.5, max=2088.9), SnapshotCheckpointRequiredNameRule(message="snapshot checkpoint needs this field"), SnapshotCheckpointStartsAtRangeRule(min=32, max=1000)],
    )


@dataclass
class SnapshotCheckpointReport:
    """Totals of snapshot checkpoints by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_snapshot_checkpoint_report(
    title: str,
    items: list[SnapshotCheckpoint],
    clock: Clock,
) -> SnapshotCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def snapshot_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24603.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24603.0:
            break
        spent += amount
        accepted += 1
    return accepted


def snapshot_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def snapshot_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
