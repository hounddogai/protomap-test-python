"""Query cost entries: the record, its policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.costops.query_cost.override_item.query_cost_milestone import QueryCostMilestone
from acme_data.domains.costops.query_cost.override_item.query_cost_override import (
    normalize_query_cost_override_code,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryCostEntryStatus(StrEnum):
    """Where a query cost entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostEntry:
    """A query cost entry as the query cost team keeps it."""

    code: str
    name: str
    null_ratio: float
    updated_at: int
    external_ref: str
    retries: int
    feature_name: str
    drift: float
    cost: float
    status: QueryCostEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostEntryStatus) -> bool:
        match self.status:
            case QueryCostEntryStatus.OPEN:
                return next_ == QueryCostEntryStatus.IN_REVIEW or next_ == QueryCostEntryStatus.RESOLVED
            case QueryCostEntryStatus.IN_REVIEW:
                match next_:
                    case QueryCostEntryStatus.RESOLVED | QueryCostEntryStatus.REOPENED:
                        return True
                return False
            case QueryCostEntryStatus.RESOLVED:
                return next_ == QueryCostEntryStatus.REOPENED or next_ == QueryCostEntryStatus.ARCHIVED
            case QueryCostEntryStatus.REOPENED:
                match next_:
                    case QueryCostEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.updated_at) + self.null_ratio, 2)

    def copy(self) -> QueryCostEntry:
        return QueryCostEntry(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            external_ref=self.external_ref,
            retries=self.retries,
            feature_name=self.feature_name,
            drift=self.drift,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_entry(code: str, name: str) -> QueryCostEntry:
    """Starts a query cost entry in status open."""
    return QueryCostEntry(
        code=code,
        name=name,
        null_ratio=0.0,
        updated_at=0,
        external_ref="",
        retries=0,
        feature_name="",
        drift=0.0,
        cost=0.0,
        status=QueryCostEntryStatus.OPEN,
    )


def probe_query_cost_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_cost_entry(score: float) -> str:
    """Names the band a query cost entry score falls in."""
    if score < 15.7:
        return "medium"
    if score < 30.5:
        return "critical"
    if score < 85.4:
        return "watch"
    return "ok"


def query_cost_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_cost_milestones_for_entry(items: list[QueryCostMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_query_cost_entries_from_milestone(items: list[QueryCostMilestone]) -> list[QueryCostEntry]:
    out: list[QueryCostEntry] = []
    for item in items:
        derived = new_query_cost_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_query_cost_entry(item: QueryCostEntry) -> str:
    return normalize_query_cost_override_code(item.code)
