"""Feature view entries: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.rollback.bundle.rollback_manifest import rollback_manifest_weight
from acme_data.domains.mlops.rollback.bundle.scheduled_rollback_bundle import ScheduledRollbackBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewEntryStatus(StrEnum):
    """Where a feature view entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewEntry:
    """A feature view entry as the feature view team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    grace_days: int
    duration_minutes: int
    row_count: int
    freshness_hours: int
    source: str
    threshold: float
    capacity: int
    notes: str
    status: FeatureViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewEntryStatus) -> bool:
        match self.status:
            case FeatureViewEntryStatus.PLANNED:
                return next_ == FeatureViewEntryStatus.IN_PROGRESS
            case FeatureViewEntryStatus.SCHEDULED:
                match next_:
                    case FeatureViewEntryStatus.IN_PROGRESS | FeatureViewEntryStatus.CANCELLED:
                        return True
                return False
            case FeatureViewEntryStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewEntryStatus.CANCELLED:
                        return True
                return False
            case FeatureViewEntryStatus.COMPLETED:
                return next_ == FeatureViewEntryStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.threshold * float(self.row_count), 2)

    def copy(self) -> FeatureViewEntry:
        return FeatureViewEntry(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            source=self.source,
            threshold=self.threshold,
            capacity=self.capacity,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_feature_view_entry(code: str, title: str) -> FeatureViewEntry:
    """Starts a feature view entry in status planned."""
    return FeatureViewEntry(
        code=code,
        title=title,
        attributes={},
        grace_days=0,
        duration_minutes=0,
        row_count=0,
        freshness_hours=0,
        source="",
        threshold=0.0,
        capacity=0,
        notes="",
        status=FeatureViewEntryStatus.PLANNED,
    )


@dataclass
class FeatureViewEntryReport:
    """Totals of feature view entries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_feature_view_entry_report(
    title: str,
    items: list[FeatureViewEntry],
    clock: Clock,
) -> FeatureViewEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16011.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16011.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_feature_view_entry_code(code: str) -> str:
    """Puts a feature view entry code in its canonical FVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVE-"):
        return clean
    return f"FVE-{clean.replace(' ', '-')}"


def merge_feature_view_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_rollback_bundles_for_entry(items: list[ScheduledRollbackBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_feature_view_entries_from_bundle(items: list[ScheduledRollbackBundle]) -> list[FeatureViewEntry]:
    out: list[FeatureViewEntry] = []
    for item in items:
        derived = new_feature_view_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_feature_view_entry(item: FeatureViewEntry) -> float:
    return rollback_manifest_weight(3, True)
