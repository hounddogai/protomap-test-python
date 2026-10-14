"""Query cost assignments: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.costops.idle_cluster.cluster_bundle.capped_idle_cluster_variance import (
    capped_idle_cluster_variance_bucket,
)
from acme_data.domains.costops.idle_cluster.cluster_bundle.legacy_idle_cluster_audit import LegacyIdleClusterAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostAssignmentStatus(StrEnum):
    """Where a query cost assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostAssignment:
    """The record of a query cost assignment and its current status."""

    code: str
    title: str
    duration_minutes: int
    unit: str
    approved: bool
    channel: str
    floor_value: float
    model_id: str
    quantity: int
    starts_at: int
    country: str
    status: QueryCostAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostAssignmentStatus) -> bool:
        match self.status:
            case QueryCostAssignmentStatus.DRAFT:
                return next_ == QueryCostAssignmentStatus.PENDING or next_ == QueryCostAssignmentStatus.ACTIVE
            case QueryCostAssignmentStatus.PENDING:
                match next_:
                    case QueryCostAssignmentStatus.SUSPENDED | QueryCostAssignmentStatus.CLOSED:
                        return True
                return False
            case QueryCostAssignmentStatus.ACTIVE:
                match next_:
                    case QueryCostAssignmentStatus.SUSPENDED | QueryCostAssignmentStatus.CLOSED:
                        return True
                return False
            case QueryCostAssignmentStatus.SUSPENDED:
                return next_ == QueryCostAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.floor_value - float(self.starts_at), 2)

    def copy(self) -> QueryCostAssignment:
        return QueryCostAssignment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            unit=self.unit,
            approved=self.approved,
            channel=self.channel,
            floor_value=self.floor_value,
            model_id=self.model_id,
            quantity=self.quantity,
            starts_at=self.starts_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_query_cost_assignment(code: str, title: str) -> QueryCostAssignment:
    """Starts a query cost assignment in status draft."""
    return QueryCostAssignment(
        code=code,
        title=title,
        duration_minutes=0,
        unit="",
        approved=False,
        channel="",
        floor_value=0.0,
        model_id="",
        quantity=0,
        starts_at=0,
        country="",
        status=QueryCostAssignmentStatus.DRAFT,
    )


@dataclass
class QueryCostAssignmentReport:
    """Totals of query cost assignments by unit."""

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


def build_query_cost_assignment_report(
    title: str,
    items: list[QueryCostAssignment],
    clock: Clock,
) -> QueryCostAssignmentReport:
    groups: dict[str, list[QueryCostAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return QueryCostAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_cost_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def query_cost_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_query_cost_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_idle_cluster_audits_for_assignment(items: list[LegacyIdleClusterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_query_cost_assignments_from_audit(items: list[LegacyIdleClusterAudit]) -> list[QueryCostAssignment]:
    out: list[QueryCostAssignment] = []
    for item in items:
        derived = new_query_cost_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_query_cost_assignment(item: QueryCostAssignment) -> str:
    return capped_idle_cluster_variance_bucket(item.net_volume())
