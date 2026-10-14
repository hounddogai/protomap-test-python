"""Global measure tiers: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalMeasureTierStatus(StrEnum):
    """Where a global measure tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalMeasureTier:
    """A global measure tier. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    model_id: str
    schema_version: int
    accuracy: float
    score: float
    discount: float
    notes: str
    owner_id: str
    status: GlobalMeasureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMeasureTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalMeasureTierStatus) -> bool:
        match self.status:
            case GlobalMeasureTierStatus.OPEN:
                match next_:
                    case GlobalMeasureTierStatus.ARCHIVED:
                        return True
                return False
            case GlobalMeasureTierStatus.IN_REVIEW:
                return next_ == GlobalMeasureTierStatus.RESOLVED or next_ == GlobalMeasureTierStatus.REOPENED
            case GlobalMeasureTierStatus.RESOLVED:
                return next_ == GlobalMeasureTierStatus.REOPENED or next_ == GlobalMeasureTierStatus.ARCHIVED
            case GlobalMeasureTierStatus.REOPENED:
                match next_:
                    case GlobalMeasureTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMeasureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global measure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(self.discount + self.score, 2)

    def copy(self) -> GlobalMeasureTier:
        return GlobalMeasureTier(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            model_id=self.model_id,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            score=self.score,
            discount=self.discount,
            notes=self.notes,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_measure_tier(code: str, title: str) -> GlobalMeasureTier:
    """Starts a global measure tier in status open."""
    return GlobalMeasureTier(
        code=code,
        title=title,
        created_at=0,
        model_id="",
        schema_version=0,
        accuracy=0.0,
        score=0.0,
        discount=0.0,
        notes="",
        owner_id="",
        status=GlobalMeasureTierStatus.OPEN,
    )


@dataclass
class GlobalMeasureTierView:
    """How screens and exports show a global measure tier."""

    code: str
    title: str
    created_at: str
    model_id_text: str
    schema_version: str
    accuracy_text: str
    score: str
    discount: str
    notes_text: str
    owner_id: str
    status_label: str


def to_global_measure_tier_view(item: GlobalMeasureTier) -> GlobalMeasureTierView:
    return GlobalMeasureTierView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        model_id_text=truncate(item.model_id, 80),
        schema_version=str(item.schema_version),
        accuracy_text=format(item.accuracy, ".2f"),
        score=format(item.score, ".2f"),
        discount=format(item.discount, ".2f"),
        notes_text=item.notes,
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_measure_tier_views(items: list[GlobalMeasureTier]) -> list[GlobalMeasureTierView]:
    views: list[GlobalMeasureTierView] = []
    for item in items:
        views.append(to_global_measure_tier_view(item))
    return views


def sum_global_measure_tier_view(view: GlobalMeasureTierView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_schema_version = int(view.schema_version)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_created_at) + float(parsed_schema_version) + parsed_accuracy


@dataclass
class GlobalMeasureTierReport:
    """Totals of global measure tiers by title."""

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


def build_global_measure_tier_report(
    title: str,
    items: list[GlobalMeasureTier],
    clock: Clock,
) -> GlobalMeasureTierReport:
    groups: dict[str, list[GlobalMeasureTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMeasureTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return GlobalMeasureTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_measure_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88474.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88474.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_measure_tier_code(code: str) -> str:
    """Puts a global measure tier code in its canonical GMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GMT-"):
        return clean
    return f"GMT-{clean.replace(' ', '-')}"
