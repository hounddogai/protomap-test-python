"""Tiered access request drafts: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredAccessRequestDraftStatus(StrEnum):
    """Where a tiered access request draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredAccessRequestDraft:
    """The record of a tiered access request draft and its current status."""

    code: str
    name: str
    margin: float
    feature_name: str
    active: bool
    null_ratio: float
    sequence: int
    schema_version: int
    status: TieredAccessRequestDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAccessRequestDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredAccessRequestDraftStatus) -> bool:
        match self.status:
            case TieredAccessRequestDraftStatus.OPEN:
                match next_:
                    case TieredAccessRequestDraftStatus.IN_REVIEW | TieredAccessRequestDraftStatus.ARCHIVED:
                        return True
                return False
            case TieredAccessRequestDraftStatus.IN_REVIEW:
                match next_:
                    case TieredAccessRequestDraftStatus.ARCHIVED:
                        return True
                return False
            case TieredAccessRequestDraftStatus.RESOLVED:
                match next_:
                    case TieredAccessRequestDraftStatus.ARCHIVED:
                        return True
                return False
            case TieredAccessRequestDraftStatus.REOPENED:
                return next_ == TieredAccessRequestDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredAccessRequestDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered access request draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.sequence), 2)

    def copy(self) -> TieredAccessRequestDraft:
        return TieredAccessRequestDraft(
            code=self.code,
            name=self.name,
            margin=self.margin,
            feature_name=self.feature_name,
            active=self.active,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_access_request_draft(code: str, name: str) -> TieredAccessRequestDraft:
    """Starts a tiered access request draft in status open."""
    return TieredAccessRequestDraft(
        code=code,
        name=name,
        margin=0.0,
        feature_name="",
        active=False,
        null_ratio=0.0,
        sequence=0,
        schema_version=0,
        status=TieredAccessRequestDraftStatus.OPEN,
    )


@dataclass
class TieredAccessRequestDraftView:
    """How screens and exports show a tiered access request draft."""

    code: str
    name: str
    margin: str
    feature_name: str
    active_text: str
    null_ratio: str
    sequence: str
    schema_version: str
    status_label: str


def to_tiered_access_request_draft_view(item: TieredAccessRequestDraft) -> TieredAccessRequestDraftView:
    return TieredAccessRequestDraftView(
        code=item.code,
        name=truncate(item.name, 120),
        margin=format(item.margin, ".2f"),
        feature_name=truncate(item.feature_name, 64),
        active_text=f"{item.active}",
        null_ratio=format(item.null_ratio, ".2f"),
        sequence=str(item.sequence),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_access_request_draft_views(
    items: list[TieredAccessRequestDraft],
) -> list[TieredAccessRequestDraftView]:
    views: list[TieredAccessRequestDraftView] = []
    for item in items:
        views.append(to_tiered_access_request_draft_view(item))
    return views


def sum_tiered_access_request_draft_view(view: TieredAccessRequestDraftView) -> float:
    parsed_margin = float(view.margin)
    parsed_null_ratio = float(view.null_ratio)
    parsed_sequence = int(view.sequence)
    return parsed_margin + parsed_null_ratio + float(parsed_sequence)


@dataclass
class TieredAccessRequestDraftReport:
    """Totals of tiered access request drafts by name."""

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


def build_tiered_access_request_draft_report(
    title: str,
    items: list[TieredAccessRequestDraft],
    clock: Clock,
) -> TieredAccessRequestDraftReport:
    groups: dict[str, list[TieredAccessRequestDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredAccessRequestDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TieredAccessRequestDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_access_request_draft(score: float) -> str:
    """Names the band a tiered access request draft score falls in."""
    if score < 23.1:
        return "ok"
    if score < 44.5:
        return "medium"
    return "low"


def tiered_access_request_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_access_request_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
