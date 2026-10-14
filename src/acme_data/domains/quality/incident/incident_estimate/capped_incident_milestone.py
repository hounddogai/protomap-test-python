"""Capped incident milestones: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedIncidentMilestoneStatus(StrEnum):
    """Where a capped incident milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedIncidentMilestone:
    """A capped incident milestone as the incident team keeps it."""

    code: str
    title: str
    owner_id: str
    pinned: bool
    checksum: str
    priority: int
    status: CappedIncidentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedIncidentMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedIncidentMilestoneStatus) -> bool:
        match self.status:
            case CappedIncidentMilestoneStatus.REQUESTED:
                return next_ == CappedIncidentMilestoneStatus.GRANTED or next_ == CappedIncidentMilestoneStatus.REVOKED
            case CappedIncidentMilestoneStatus.GRANTED:
                match next_:
                    case CappedIncidentMilestoneStatus.EXPIRED:
                        return True
                return False
            case CappedIncidentMilestoneStatus.REVOKED:
                return next_ == CappedIncidentMilestoneStatus.EXPIRED
        return False

    def move_to(self, next_: CappedIncidentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped incident milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> CappedIncidentMilestone:
        return CappedIncidentMilestone(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            pinned=self.pinned,
            checksum=self.checksum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_incident_milestone(code: str, title: str) -> CappedIncidentMilestone:
    """Starts a capped incident milestone in status requested."""
    return CappedIncidentMilestone(
        code=code,
        title=title,
        owner_id="",
        pinned=False,
        checksum="",
        priority=0,
        status=CappedIncidentMilestoneStatus.REQUESTED,
    )


@dataclass
class CappedIncidentMilestoneView:
    """How screens and exports show a capped incident milestone."""

    code_text: str
    title: str
    owner_id: str
    pinned: str
    checksum: str
    priority: str
    status_label: str


def to_capped_incident_milestone_view(item: CappedIncidentMilestone) -> CappedIncidentMilestoneView:
    return CappedIncidentMilestoneView(
        code_text=item.code,
        title=item.title,
        owner_id=item.owner_id,
        pinned=f"{item.pinned}",
        checksum=item.checksum,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_capped_incident_milestone_views(items: list[CappedIncidentMilestone]) -> list[CappedIncidentMilestoneView]:
    views: list[CappedIncidentMilestoneView] = []
    for item in items:
        views.append(to_capped_incident_milestone_view(item))
    return views


def sum_capped_incident_milestone_view(view: CappedIncidentMilestoneView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class CappedIncidentMilestoneReport:
    """Totals of capped incident milestones by title."""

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


def build_capped_incident_milestone_report(
    title: str,
    items: list[CappedIncidentMilestone],
    clock: Clock,
) -> CappedIncidentMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedIncidentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_incident_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36114.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36114.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_incident_milestone(score: float) -> str:
    """Names the band a capped incident milestone score falls in."""
    if score < 29.1:
        return "high"
    if score < 98.3:
        return "elevated"
    return "low"


def normalize_capped_incident_milestone_code(code: str) -> str:
    """Puts a capped incident milestone code in its canonical CIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CIM-"):
        return clean
    return f"CIM-{clean.replace(' ', '-')}"


def capped_incident_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
