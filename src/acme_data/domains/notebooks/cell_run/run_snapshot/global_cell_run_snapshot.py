"""Global cell run snapshots: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.agreement.adaptive_snapshot_adjustment import (
    AdaptiveSnapshotAdjustment,
    adaptive_snapshot_adjustment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCellRunSnapshotStatus(StrEnum):
    """Where a global cell run snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCellRunSnapshot:
    """One global cell run snapshot, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    contact_email: str
    duration_minutes: int
    status: GlobalCellRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCellRunSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCellRunSnapshotStatus) -> bool:
        match self.status:
            case GlobalCellRunSnapshotStatus.DRAFT:
                match next_:
                    case GlobalCellRunSnapshotStatus.ACTIVE | GlobalCellRunSnapshotStatus.SUSPENDED:
                        return True
                return False
            case GlobalCellRunSnapshotStatus.PENDING:
                return next_ == GlobalCellRunSnapshotStatus.SUSPENDED or next_ == GlobalCellRunSnapshotStatus.CLOSED
            case GlobalCellRunSnapshotStatus.ACTIVE:
                match next_:
                    case GlobalCellRunSnapshotStatus.SUSPENDED:
                        return True
                return False
            case GlobalCellRunSnapshotStatus.SUSPENDED:
                return next_ == GlobalCellRunSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: GlobalCellRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cell run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.version), 2)

    def copy(self) -> GlobalCellRunSnapshot:
        return GlobalCellRunSnapshot(
            code=self.code,
            label=self.label,
            version=self.version,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_cell_run_snapshot(code: str, label: str) -> GlobalCellRunSnapshot:
    """Starts a global cell run snapshot in status draft."""
    return GlobalCellRunSnapshot(
        code=code,
        label=label,
        version=0,
        contact_email="",
        duration_minutes=0,
        status=GlobalCellRunSnapshotStatus.DRAFT,
    )


class GlobalCellRunSnapshotRule(Protocol):
    """A rule a global cell run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCellRunSnapshot) -> list[str]: ...


@dataclass
class GlobalCellRunSnapshotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCellRunSnapshot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCellRunSnapshotContactEmailLengthRule:
    max_length: int

    def check(self, item: GlobalCellRunSnapshot) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCellRunSnapshotRequiredCodeRule:
    message: str

    def check(self, item: GlobalCellRunSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCellRunSnapshotValidator:
    """Runs every rule of a global cell run snapshot."""

    rules: list[GlobalCellRunSnapshotRule]

    def validate(self, item: GlobalCellRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCellRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCellRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cell_run_snapshot_validator() -> GlobalCellRunSnapshotValidator:
    return GlobalCellRunSnapshotValidator(
        rules=[GlobalCellRunSnapshotDurationMinutesRangeRule(min=80, max=86400), GlobalCellRunSnapshotContactEmailLengthRule(max_length=120), GlobalCellRunSnapshotRequiredCodeRule(message="global cell run snapshot needs this field")],
    )


@dataclass
class GlobalCellRunSnapshotReport:
    """Totals of global cell run snapshots by label."""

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


def build_global_cell_run_snapshot_report(
    title: str,
    items: list[GlobalCellRunSnapshot],
    clock: Clock,
) -> GlobalCellRunSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalCellRunSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_cell_run_snapshot_code(code: str) -> str:
    """Puts a global cell run snapshot code in its canonical GCRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCRS-"):
        return clean
    return f"GCRS-{clean.replace(' ', '-')}"


def merge_global_cell_run_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_cell_run_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_snapshot_adjustments_for_snapshot(
    items: list[AdaptiveSnapshotAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_global_cell_run_snapshots_from_adjustment(
    items: list[AdaptiveSnapshotAdjustment],
) -> list[GlobalCellRunSnapshot]:
    out: list[GlobalCellRunSnapshot] = []
    for item in items:
        derived = new_global_cell_run_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_global_cell_run_snapshot(item: GlobalCellRunSnapshot) -> str:
    return adaptive_snapshot_adjustment_bucket(item.net_total())
