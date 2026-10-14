"""View entries: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.semantic.query_plan.override_item.query_plan_draft import (
    QueryPlanDraft,
    query_plan_draft_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewEntryStatus(StrEnum):
    """Where a view entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ViewEntry:
    """The record of a view entry and its current status."""

    code: str
    name: str
    score: float
    summary: str
    margin: float
    retries: int
    budget: float
    unit: str
    sample_rate: float
    status: ViewEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ViewEntryStatus) -> bool:
        match self.status:
            case ViewEntryStatus.NEW:
                match next_:
                    case ViewEntryStatus.QUEUED | ViewEntryStatus.RUNNING:
                        return True
                return False
            case ViewEntryStatus.QUEUED:
                match next_:
                    case ViewEntryStatus.FAILED:
                        return True
                return False
            case ViewEntryStatus.RUNNING:
                return next_ == ViewEntryStatus.FAILED
            case ViewEntryStatus.DONE:
                return next_ == ViewEntryStatus.FAILED
        return False

    def move_to(self, next_: ViewEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view entry'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.score + self.budget, 2)

    def copy(self) -> ViewEntry:
        return ViewEntry(
            code=self.code,
            name=self.name,
            score=self.score,
            summary=self.summary,
            margin=self.margin,
            retries=self.retries,
            budget=self.budget,
            unit=self.unit,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_view_entry(code: str, name: str) -> ViewEntry:
    """Starts a view entry in status new."""
    return ViewEntry(
        code=code,
        name=name,
        score=0.0,
        summary="",
        margin=0.0,
        retries=0,
        budget=0.0,
        unit="",
        sample_rate=0.0,
        status=ViewEntryStatus.NEW,
    )


@dataclass
class ViewEntryReport:
    """Totals of view entries by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_view_entry_report(title: str, items: list[ViewEntry], clock: Clock) -> ViewEntryReport:
    groups: dict[str, list[ViewEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ViewEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_view_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_query_plan_drafts_for_entry(items: list[QueryPlanDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_view_entries_from_draft(items: list[QueryPlanDraft]) -> list[ViewEntry]:
    out: list[ViewEntry] = []
    for item in items:
        derived = new_view_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_view_entry(item: ViewEntry) -> str:
    return query_plan_draft_bucket(item.weighted_value())
