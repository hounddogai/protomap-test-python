"""Notebook claims: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookClaimStatus(StrEnum):
    """Where a notebook claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class NotebookClaim:
    """The record of a notebook claim and its current status."""

    code: str
    title: str
    grace_days: int
    bytes_scanned: int
    capacity: int
    pinned: bool
    notes: str
    amount: float
    label: str
    expires_at: int
    starts_at: int
    status: NotebookClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookClaimStatus) -> bool:
        match self.status:
            case NotebookClaimStatus.CREATED:
                return next_ == NotebookClaimStatus.RETIRED
            case NotebookClaimStatus.VALIDATED:
                return next_ == NotebookClaimStatus.PUBLISHED or next_ == NotebookClaimStatus.RETIRED
            case NotebookClaimStatus.PUBLISHED:
                match next_:
                    case NotebookClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'notebook claim'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.grace_days) * self.amount, 2)

    def copy(self) -> NotebookClaim:
        return NotebookClaim(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            capacity=self.capacity,
            pinned=self.pinned,
            notes=self.notes,
            amount=self.amount,
            label=self.label,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_claim(code: str, title: str) -> NotebookClaim:
    """Starts a notebook claim in status created."""
    return NotebookClaim(
        code=code,
        title=title,
        grace_days=0,
        bytes_scanned=0,
        capacity=0,
        pinned=False,
        notes="",
        amount=0.0,
        label="",
        expires_at=0,
        starts_at=0,
        status=NotebookClaimStatus.CREATED,
    )


@dataclass
class NotebookClaimView:
    """How screens and exports show a notebook claim."""

    code: str
    title: str
    grace_days: str
    bytes_scanned_text: str
    capacity_text: str
    pinned: str
    notes_text: str
    amount: str
    label: str
    expires_at: str
    starts_at: str
    status_label: str


def to_notebook_claim_view(item: NotebookClaim) -> NotebookClaimView:
    return NotebookClaimView(
        code=item.code,
        title=item.title,
        grace_days=str(item.grace_days),
        bytes_scanned_text=str(item.bytes_scanned),
        capacity_text=str(item.capacity),
        pinned=f"{item.pinned}",
        notes_text=truncate(item.notes, 80),
        amount=format(item.amount, ".2f"),
        label=item.label,
        expires_at=str(item.expires_at),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_claim_views(items: list[NotebookClaim]) -> list[NotebookClaimView]:
    views: list[NotebookClaimView] = []
    for item in items:
        views.append(to_notebook_claim_view(item))
    return views


def sum_notebook_claim_view(view: NotebookClaimView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_grace_days) + float(parsed_bytes_scanned) + float(parsed_capacity)


@dataclass
class NotebookClaimReport:
    """Totals of notebook claims by title."""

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


def build_notebook_claim_report(title: str, items: list[NotebookClaim], clock: Clock) -> NotebookClaimReport:
    groups: dict[str, list[NotebookClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return NotebookClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_notebook_claim_code(code: str) -> str:
    """Puts a notebook claim code in its canonical NC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NC-"):
        return clean
    return f"NC-{clean.replace(' ', '-')}"


def notebook_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def notebook_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
