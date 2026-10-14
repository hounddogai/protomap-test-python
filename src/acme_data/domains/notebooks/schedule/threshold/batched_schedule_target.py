"""Batched schedule targets: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_cycle.pending_export_cycle import (
    PendingExportCycle,
    classify_pending_export_cycle,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedScheduleTargetStatus(StrEnum):
    """Where a batched schedule target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedScheduleTarget:
    """A batched schedule target as the schedule team keeps it."""

    code: str
    label: str
    starts_at: int
    job_id: str
    floor_value: float
    ratio: float
    checksum: str
    duration_minutes: int
    status: BatchedScheduleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedScheduleTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedScheduleTargetStatus) -> bool:
        match self.status:
            case BatchedScheduleTargetStatus.REQUESTED:
                match next_:
                    case BatchedScheduleTargetStatus.EXPIRED:
                        return True
                return False
            case BatchedScheduleTargetStatus.GRANTED:
                return next_ == BatchedScheduleTargetStatus.REVOKED or next_ == BatchedScheduleTargetStatus.EXPIRED
            case BatchedScheduleTargetStatus.REVOKED:
                return next_ == BatchedScheduleTargetStatus.EXPIRED
        return False

    def move_to(self, next_: BatchedScheduleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schedule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched schedule target'} {self.code}"

    def effective_value(self) -> float:
        return round(self.floor_value * float(self.starts_at), 2)

    def copy(self) -> BatchedScheduleTarget:
        return BatchedScheduleTarget(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            job_id=self.job_id,
            floor_value=self.floor_value,
            ratio=self.ratio,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_schedule_target(code: str, label: str) -> BatchedScheduleTarget:
    """Starts a batched schedule target in status requested."""
    return BatchedScheduleTarget(
        code=code,
        label=label,
        starts_at=0,
        job_id="",
        floor_value=0.0,
        ratio=0.0,
        checksum="",
        duration_minutes=0,
        status=BatchedScheduleTargetStatus.REQUESTED,
    )


class BatchedScheduleTargetRule(Protocol):
    """A rule a batched schedule target must pass. Check returns its problems, or none."""

    def check(self, item: BatchedScheduleTarget) -> list[str]: ...


@dataclass
class BatchedScheduleTargetLabelLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleTargetCodeLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleTargetRequiredLabelRule:
    message: str

    def check(self, item: BatchedScheduleTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedScheduleTargetDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedScheduleTarget) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class BatchedScheduleTargetValidator:
    """Runs every rule of a batched schedule target."""

    rules: list[BatchedScheduleTargetRule]

    def validate(self, item: BatchedScheduleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedScheduleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedScheduleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schedule_target_validator() -> BatchedScheduleTargetValidator:
    return BatchedScheduleTargetValidator(
        rules=[BatchedScheduleTargetLabelLengthRule(max_length=86400), BatchedScheduleTargetCodeLengthRule(max_length=80), BatchedScheduleTargetRequiredLabelRule(message="batched schedule target needs a value"), BatchedScheduleTargetDurationMinutesRangeRule(min=16, max=3600)],
    )


@dataclass
class BatchedScheduleTargetReport:
    """Totals of batched schedule targets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_batched_schedule_target_report(
    title: str,
    items: list[BatchedScheduleTarget],
    clock: Clock,
) -> BatchedScheduleTargetReport:
    groups: dict[str, list[BatchedScheduleTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedScheduleTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedScheduleTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_schedule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_schedule_target(score: float) -> str:
    """Names the band a batched schedule target score falls in."""
    if score < 22.1:
        return "high"
    if score < 53.6:
        return "ok"
    if score < 79.4:
        return "minimal"
    if score < 91.7:
        return "medium"
    return "low"


def summarize_pending_export_cycles_for_target(items: list[PendingExportCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_batched_schedule_targets_from_cycle(items: list[PendingExportCycle]) -> list[BatchedScheduleTarget]:
    out: list[BatchedScheduleTarget] = []
    for item in items:
        derived = new_batched_schedule_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_batched_schedule_target(item: BatchedScheduleTarget) -> str:
    return classify_pending_export_cycle(item.effective_value())
