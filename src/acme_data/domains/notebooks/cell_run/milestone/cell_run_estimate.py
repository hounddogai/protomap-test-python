"""Cell run estimates: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunEstimateStatus(StrEnum):
    """Where a cell run estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunEstimate:
    """The record of a cell run estimate and its current status."""

    code: str
    title: str
    drift: float
    label: str
    margin: float
    active: bool
    row_count: int
    segment: str
    summary: str
    priority: int
    owner_id: str
    status: CellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunEstimateStatus) -> bool:
        match self.status:
            case CellRunEstimateStatus.OPEN:
                return next_ == CellRunEstimateStatus.IN_REVIEW or next_ == CellRunEstimateStatus.RESOLVED
            case CellRunEstimateStatus.IN_REVIEW:
                match next_:
                    case CellRunEstimateStatus.RESOLVED:
                        return True
                return False
            case CellRunEstimateStatus.RESOLVED:
                match next_:
                    case CellRunEstimateStatus.REOPENED:
                        return True
                return False
            case CellRunEstimateStatus.REOPENED:
                return next_ == CellRunEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: CellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.priority) * float(self.row_count), 2)

    def copy(self) -> CellRunEstimate:
        return CellRunEstimate(
            code=self.code,
            title=self.title,
            drift=self.drift,
            label=self.label,
            margin=self.margin,
            active=self.active,
            row_count=self.row_count,
            segment=self.segment,
            summary=self.summary,
            priority=self.priority,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cell_run_estimate(code: str, title: str) -> CellRunEstimate:
    """Starts a cell run estimate in status open."""
    return CellRunEstimate(
        code=code,
        title=title,
        drift=0.0,
        label="",
        margin=0.0,
        active=False,
        row_count=0,
        segment="",
        summary="",
        priority=0,
        owner_id="",
        status=CellRunEstimateStatus.OPEN,
    )


@dataclass
class CellRunEstimateView:
    """How screens and exports show a cell run estimate."""

    code_text: str
    title: str
    drift: str
    label_text: str
    margin: str
    active: str
    row_count_text: str
    segment: str
    summary: str
    priority: str
    owner_id: str
    status_label: str


def to_cell_run_estimate_view(item: CellRunEstimate) -> CellRunEstimateView:
    return CellRunEstimateView(
        code_text=truncate(item.code, 80),
        title=item.title,
        drift=format(item.drift, ".2f"),
        label_text=item.label,
        margin=format(item.margin, ".2f"),
        active=f"{item.active}",
        row_count_text=str(item.row_count),
        segment=item.segment,
        summary=item.summary,
        priority=str(item.priority),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_estimate_views(items: list[CellRunEstimate]) -> list[CellRunEstimateView]:
    views: list[CellRunEstimateView] = []
    for item in items:
        views.append(to_cell_run_estimate_view(item))
    return views


def sum_cell_run_estimate_view(view: CellRunEstimateView) -> float:
    parsed_drift = float(view.drift)
    parsed_margin = float(view.margin)
    parsed_row_count = int(view.row_count_text)
    return parsed_drift + parsed_margin + float(parsed_row_count)


@dataclass
class CellRunEstimateReport:
    """Totals of cell run estimates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_cell_run_estimate_report(title: str, items: list[CellRunEstimate], clock: Clock) -> CellRunEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CellRunEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def cell_run_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27064.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27064.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_cell_run_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cell_run_estimate(score: float) -> str:
    """Names the band a cell run estimate score falls in."""
    if score < 56.3:
        return "high"
    if score < 85.7:
        return "critical"
    return "watch"
