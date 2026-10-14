"""Strict budget milestones: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictBudgetMilestoneStatus(StrEnum):
    """Where a strict budget milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictBudgetMilestone:
    """A strict budget milestone. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    source: str
    drift: float
    region: str
    updated_at: int
    owner_id: str
    status: StrictBudgetMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictBudgetMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictBudgetMilestoneStatus) -> bool:
        match self.status:
            case StrictBudgetMilestoneStatus.DRAFT:
                return next_ == StrictBudgetMilestoneStatus.SUSPENDED
            case StrictBudgetMilestoneStatus.PENDING:
                return next_ == StrictBudgetMilestoneStatus.SUSPENDED
            case StrictBudgetMilestoneStatus.ACTIVE:
                match next_:
                    case StrictBudgetMilestoneStatus.SUSPENDED | StrictBudgetMilestoneStatus.CLOSED:
                        return True
                return False
            case StrictBudgetMilestoneStatus.SUSPENDED:
                match next_:
                    case StrictBudgetMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictBudgetMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict budget milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) * self.drift, 2)

    def copy(self) -> StrictBudgetMilestone:
        return StrictBudgetMilestone(
            code=self.code,
            title=self.title,
            archived=self.archived,
            source=self.source,
            drift=self.drift,
            region=self.region,
            updated_at=self.updated_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_budget_milestone(code: str, title: str) -> StrictBudgetMilestone:
    """Starts a strict budget milestone in status draft."""
    return StrictBudgetMilestone(
        code=code,
        title=title,
        archived=False,
        source="",
        drift=0.0,
        region="",
        updated_at=0,
        owner_id="",
        status=StrictBudgetMilestoneStatus.DRAFT,
    )


@dataclass
class StrictBudgetMilestoneView:
    """How screens and exports show a strict budget milestone."""

    code: str
    title: str
    archived: str
    source_text: str
    drift_text: str
    region: str
    updated_at: str
    owner_id: str
    status_label: str


def to_strict_budget_milestone_view(item: StrictBudgetMilestone) -> StrictBudgetMilestoneView:
    return StrictBudgetMilestoneView(
        code=item.code,
        title=item.title,
        archived=f"{item.archived}",
        source_text=truncate(item.source, 40),
        drift_text=format(item.drift, ".2f"),
        region=truncate(item.region, 40),
        updated_at=str(item.updated_at),
        owner_id=truncate(item.owner_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_budget_milestone_views(items: list[StrictBudgetMilestone]) -> list[StrictBudgetMilestoneView]:
    views: list[StrictBudgetMilestoneView] = []
    for item in items:
        views.append(to_strict_budget_milestone_view(item))
    return views


def sum_strict_budget_milestone_view(view: StrictBudgetMilestoneView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_drift + float(parsed_updated_at)


@dataclass
class StrictBudgetMilestoneReport:
    """Totals of strict budget milestones by source."""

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


def build_strict_budget_milestone_report(
    title: str,
    items: list[StrictBudgetMilestone],
    clock: Clock,
) -> StrictBudgetMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictBudgetMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_budget_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-budget-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_strict_budget_milestone(score: float) -> str:
    """Names the band a strict budget milestone score falls in."""
    if score < 61.4:
        return "medium"
    if score < 93.1:
        return "elevated"
    return "critical"


def strict_budget_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
