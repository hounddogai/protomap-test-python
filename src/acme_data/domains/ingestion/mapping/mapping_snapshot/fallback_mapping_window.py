"""Fallback mapping windows: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackMappingWindowStatus(StrEnum):
    """Where a fallback mapping window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackMappingWindow:
    """A fallback mapping window. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    window_days: int
    score: float
    duration_minutes: int
    null_ratio: float
    partition: str
    source: str
    status: FallbackMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMappingWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackMappingWindowStatus) -> bool:
        match self.status:
            case FallbackMappingWindowStatus.PROPOSED:
                match next_:
                    case FallbackMappingWindowStatus.REJECTED:
                        return True
                return False
            case FallbackMappingWindowStatus.APPROVED:
                return next_ == FallbackMappingWindowStatus.REJECTED or next_ == FallbackMappingWindowStatus.WITHDRAWN
            case FallbackMappingWindowStatus.REJECTED:
                match next_:
                    case FallbackMappingWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback mapping window'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.duration_minutes) + float(self.window_days), 2)

    def copy(self) -> FallbackMappingWindow:
        return FallbackMappingWindow(
            code=self.code,
            name=self.name,
            currency=self.currency,
            window_days=self.window_days,
            score=self.score,
            duration_minutes=self.duration_minutes,
            null_ratio=self.null_ratio,
            partition=self.partition,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_mapping_window(code: str, name: str) -> FallbackMappingWindow:
    """Starts a fallback mapping window in status proposed."""
    return FallbackMappingWindow(
        code=code,
        name=name,
        currency="",
        window_days=0,
        score=0.0,
        duration_minutes=0,
        null_ratio=0.0,
        partition="",
        source="",
        status=FallbackMappingWindowStatus.PROPOSED,
    )


@dataclass
class FallbackMappingWindowView:
    """How screens and exports show a fallback mapping window."""

    code_text: str
    name: str
    currency_text: str
    window_days: str
    score: str
    duration_minutes_text: str
    null_ratio: str
    partition: str
    source: str
    status_label: str


def to_fallback_mapping_window_view(item: FallbackMappingWindow) -> FallbackMappingWindowView:
    return FallbackMappingWindowView(
        code_text=truncate(item.code, 120),
        name=item.name,
        currency_text=item.currency,
        window_days=str(item.window_days),
        score=format(item.score, ".2f"),
        duration_minutes_text=str(item.duration_minutes),
        null_ratio=format(item.null_ratio, ".2f"),
        partition=item.partition,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_mapping_window_views(items: list[FallbackMappingWindow]) -> list[FallbackMappingWindowView]:
    views: list[FallbackMappingWindowView] = []
    for item in items:
        views.append(to_fallback_mapping_window_view(item))
    return views


def sum_fallback_mapping_window_view(view: FallbackMappingWindowView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_score = float(view.score)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_window_days) + parsed_score + float(parsed_duration_minutes)


@dataclass
class FallbackMappingWindowReport:
    """Totals of fallback mapping windows by source."""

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


def build_fallback_mapping_window_report(
    title: str,
    items: list[FallbackMappingWindow],
    clock: Clock,
) -> FallbackMappingWindowReport:
    groups: dict[str, list[FallbackMappingWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackMappingWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return FallbackMappingWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_mapping_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30202.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30202.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_mapping_window(score: float) -> str:
    """Names the band a fallback mapping window score falls in."""
    if score < 34.8:
        return "critical"
    if score < 38.5:
        return "minimal"
    return "medium"


def fallback_mapping_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_fallback_mapping_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
