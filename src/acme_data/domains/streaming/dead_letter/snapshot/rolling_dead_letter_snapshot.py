"""Rolling dead letter snapshots: the record, its reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeadLetterSnapshotStatus(StrEnum):
    """Where a rolling dead letter snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingDeadLetterSnapshot:
    """One rolling dead letter snapshot, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    label: str
    job_id: str
    owner_id: str
    status: RollingDeadLetterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeadLetterSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingDeadLetterSnapshotStatus) -> bool:
        match self.status:
            case RollingDeadLetterSnapshotStatus.OPEN:
                return next_ == RollingDeadLetterSnapshotStatus.IN_REVIEW
            case RollingDeadLetterSnapshotStatus.IN_REVIEW:
                return next_ == RollingDeadLetterSnapshotStatus.REOPENED or next_ == RollingDeadLetterSnapshotStatus.ARCHIVED
            case RollingDeadLetterSnapshotStatus.RESOLVED:
                return next_ == RollingDeadLetterSnapshotStatus.REOPENED
            case RollingDeadLetterSnapshotStatus.REOPENED:
                return next_ == RollingDeadLetterSnapshotStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingDeadLetterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dead letter snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> RollingDeadLetterSnapshot:
        return RollingDeadLetterSnapshot(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            label=self.label,
            job_id=self.job_id,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_dead_letter_snapshot(code: str, title: str) -> RollingDeadLetterSnapshot:
    """Starts a rolling dead letter snapshot in status open."""
    return RollingDeadLetterSnapshot(
        code=code,
        title=title,
        expires_at=0,
        label="",
        job_id="",
        owner_id="",
        status=RollingDeadLetterSnapshotStatus.OPEN,
    )


@dataclass
class RollingDeadLetterSnapshotReport:
    """Totals of rolling dead letter snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_dead_letter_snapshot_report(
    title: str,
    items: list[RollingDeadLetterSnapshot],
    clock: Clock,
) -> RollingDeadLetterSnapshotReport:
    groups: dict[str, list[RollingDeadLetterSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeadLetterSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingDeadLetterSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_dead_letter_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_dead_letter_snapshot_code(code: str) -> str:
    """Puts a rolling dead letter snapshot code in its canonical RDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDLS-"):
        return clean
    return f"RDLS-{clean.replace(' ', '-')}"


def merge_rolling_dead_letter_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
