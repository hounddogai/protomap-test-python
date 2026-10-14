"""Sync run checkpoints: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunCheckpointStatus(StrEnum):
    """Where a sync run checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SyncRunCheckpoint:
    """One sync run checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    discount: float
    column: str
    ceiling: float
    threshold: float
    reviewer: str
    null_ratio: float
    status: SyncRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SyncRunCheckpointStatus) -> bool:
        match self.status:
            case SyncRunCheckpointStatus.OPEN:
                match next_:
                    case SyncRunCheckpointStatus.RESOLVED:
                        return True
                return False
            case SyncRunCheckpointStatus.IN_REVIEW:
                match next_:
                    case SyncRunCheckpointStatus.ARCHIVED:
                        return True
                return False
            case SyncRunCheckpointStatus.RESOLVED:
                match next_:
                    case SyncRunCheckpointStatus.ARCHIVED:
                        return True
                return False
            case SyncRunCheckpointStatus.REOPENED:
                match next_:
                    case SyncRunCheckpointStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_total(self) -> float:
        return round(self.discount * self.null_ratio, 2)

    def copy(self) -> SyncRunCheckpoint:
        return SyncRunCheckpoint(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            discount=self.discount,
            column=self.column,
            ceiling=self.ceiling,
            threshold=self.threshold,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_checkpoint(code: str, name: str) -> SyncRunCheckpoint:
    """Starts a sync run checkpoint in status open."""
    return SyncRunCheckpoint(
        code=code,
        name=name,
        pinned=False,
        discount=0.0,
        column="",
        ceiling=0.0,
        threshold=0.0,
        reviewer="",
        null_ratio=0.0,
        status=SyncRunCheckpointStatus.OPEN,
    )


class SyncRunCheckpointRule(Protocol):
    """A rule a sync run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunCheckpoint) -> list[str]: ...


@dataclass
class SyncRunCheckpointRequiredNameRule:
    message: str

    def check(self, item: SyncRunCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunCheckpointAllowedColumnRule:
    allowed: list[str]

    def check(self, item: SyncRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is inconsistent"]
        return []


@dataclass
class SyncRunCheckpointNameLengthRule:
    max_length: int

    def check(self, item: SyncRunCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunCheckpointValidator:
    """Runs every rule of a sync run checkpoint."""

    rules: list[SyncRunCheckpointRule]

    def validate(self, item: SyncRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_checkpoint_validator() -> SyncRunCheckpointValidator:
    return SyncRunCheckpointValidator(
        rules=[SyncRunCheckpointRequiredNameRule(message="sync run checkpoint needs a value"), SyncRunCheckpointAllowedColumnRule(allowed=["legacy", "seasonal", "seasonal"]), SyncRunCheckpointNameLengthRule(max_length=32)],
    )


@dataclass
class SyncRunCheckpointReport:
    """Totals of sync run checkpoints by name."""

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


def build_sync_run_checkpoint_report(
    title: str,
    items: list[SyncRunCheckpoint],
    clock: Clock,
) -> SyncRunCheckpointReport:
    groups: dict[str, list[SyncRunCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SyncRunCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def sync_run_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80530.0:
            break
        spent += amount
        accepted += 1
    return accepted
