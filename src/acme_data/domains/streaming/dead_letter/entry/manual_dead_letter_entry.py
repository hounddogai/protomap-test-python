"""Manual dead letter entries: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualDeadLetterEntryStatus(StrEnum):
    """Where a manual dead letter entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualDeadLetterEntry:
    """The record of a manual dead letter entry and its current status."""

    code: str
    title: str
    limit: int
    duration_minutes: int
    notes: str
    category: str
    grace_days: int
    partition: str
    bytes_scanned: int
    pinned: bool
    floor_value: float
    status: ManualDeadLetterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeadLetterEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualDeadLetterEntryStatus) -> bool:
        match self.status:
            case ManualDeadLetterEntryStatus.PROPOSED:
                match next_:
                    case ManualDeadLetterEntryStatus.APPROVED | ManualDeadLetterEntryStatus.REJECTED:
                        return True
                return False
            case ManualDeadLetterEntryStatus.APPROVED:
                match next_:
                    case ManualDeadLetterEntryStatus.REJECTED | ManualDeadLetterEntryStatus.WITHDRAWN:
                        return True
                return False
            case ManualDeadLetterEntryStatus.REJECTED:
                return next_ == ManualDeadLetterEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualDeadLetterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual dead letter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(self.floor_value * float(self.duration_minutes), 2)

    def copy(self) -> ManualDeadLetterEntry:
        return ManualDeadLetterEntry(
            code=self.code,
            title=self.title,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            category=self.category,
            grace_days=self.grace_days,
            partition=self.partition,
            bytes_scanned=self.bytes_scanned,
            pinned=self.pinned,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_dead_letter_entry(code: str, title: str) -> ManualDeadLetterEntry:
    """Starts a manual dead letter entry in status proposed."""
    return ManualDeadLetterEntry(
        code=code,
        title=title,
        limit=0,
        duration_minutes=0,
        notes="",
        category="",
        grace_days=0,
        partition="",
        bytes_scanned=0,
        pinned=False,
        floor_value=0.0,
        status=ManualDeadLetterEntryStatus.PROPOSED,
    )


@dataclass
class ManualDeadLetterEntryView:
    """How screens and exports show a manual dead letter entry."""

    code: str
    title: str
    limit: str
    duration_minutes: str
    notes_text: str
    category: str
    grace_days: str
    partition: str
    bytes_scanned_text: str
    pinned_text: str
    floor_value: str
    status_label: str


def to_manual_dead_letter_entry_view(item: ManualDeadLetterEntry) -> ManualDeadLetterEntryView:
    return ManualDeadLetterEntryView(
        code=truncate(item.code, 40),
        title=item.title,
        limit=str(item.limit),
        duration_minutes=str(item.duration_minutes),
        notes_text=item.notes,
        category=item.category,
        grace_days=str(item.grace_days),
        partition=item.partition,
        bytes_scanned_text=str(item.bytes_scanned),
        pinned_text=f"{item.pinned}",
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_dead_letter_entry_views(items: list[ManualDeadLetterEntry]) -> list[ManualDeadLetterEntryView]:
    views: list[ManualDeadLetterEntryView] = []
    for item in items:
        views.append(to_manual_dead_letter_entry_view(item))
    return views


def sum_manual_dead_letter_entry_view(view: ManualDeadLetterEntryView) -> float:
    parsed_limit = int(view.limit)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_limit) + float(parsed_duration_minutes) + float(parsed_grace_days)


@dataclass
class ManualDeadLetterEntryReport:
    """Totals of manual dead letter entries by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_dead_letter_entry_report(
    title: str,
    items: list[ManualDeadLetterEntry],
    clock: Clock,
) -> ManualDeadLetterEntryReport:
    groups: dict[str, list[ManualDeadLetterEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualDeadLetterEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ManualDeadLetterEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_dead_letter_entry_code(code: str) -> str:
    """Puts a manual dead letter entry code in its canonical MDLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDLE-"):
        return clean
    return f"MDLE-{clean.replace(' ', '-')}"


def manual_dead_letter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
