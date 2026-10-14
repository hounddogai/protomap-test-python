"""Warehouse credit requests: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.mapping.chargeback_baseline import chargeback_baseline_weight
from acme_data.domains.costops.chargeback.mapping.regional_chargeback_summary import RegionalChargebackSummary
from acme_data.domains.costops.warehouse_credit.mapping.adaptive_warehouse_credit_baseline import (
    adaptive_warehouse_credit_baseline_bucket,
)
from acme_data.domains.costops.warehouse_credit.mapping.pending_warehouse_credit_policy import (
    PendingWarehouseCreditPolicy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WarehouseCreditRequestStatus(StrEnum):
    """Where a warehouse credit request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WarehouseCreditRequest:
    """A warehouse credit request. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    grace_days: int
    cost: float
    notes: str
    summary: str
    expires_at: int
    visible: bool
    status: WarehouseCreditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditRequestStatus) -> bool:
        match self.status:
            case WarehouseCreditRequestStatus.OPEN:
                return next_ == WarehouseCreditRequestStatus.IN_REVIEW or next_ == WarehouseCreditRequestStatus.RESOLVED
            case WarehouseCreditRequestStatus.IN_REVIEW:
                return next_ == WarehouseCreditRequestStatus.RESOLVED
            case WarehouseCreditRequestStatus.RESOLVED:
                return next_ == WarehouseCreditRequestStatus.REOPENED or next_ == WarehouseCreditRequestStatus.ARCHIVED
            case WarehouseCreditRequestStatus.REOPENED:
                return next_ == WarehouseCreditRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: WarehouseCreditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.cost * float(self.grace_days), 2)

    def copy(self) -> WarehouseCreditRequest:
        return WarehouseCreditRequest(
            code=self.code,
            label=self.label,
            description=self.description,
            grace_days=self.grace_days,
            cost=self.cost,
            notes=self.notes,
            summary=self.summary,
            expires_at=self.expires_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_request(code: str, label: str) -> WarehouseCreditRequest:
    """Starts a warehouse credit request in status open."""
    return WarehouseCreditRequest(
        code=code,
        label=label,
        description="",
        grace_days=0,
        cost=0.0,
        notes="",
        summary="",
        expires_at=0,
        visible=False,
        status=WarehouseCreditRequestStatus.OPEN,
    )


class WarehouseCreditRequestModifier(Protocol):
    """One step of the warehouse credit request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditRequest, value: float) -> float: ...


@dataclass
class PercentWarehouseCreditRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWarehouseCreditRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditRequestEngine:
    """Runs the warehouse credit request steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditRequest) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_request_engine(flags: Registry) -> WarehouseCreditRequestEngine:
    return WarehouseCreditRequestEngine(
        steps=[PercentWarehouseCreditRequestAdjuster(percent=9.6), FlaggedWarehouseCreditRequestAdjuster(flags=flags, flag="warehouse-credit-request-primary", percent=-8.5), TieredWarehouseCreditRequestAdjuster(bounds=[312.0, 1197.0, 4918.0], rates=[0.88, 1.1, 0.99])],
        trace=[],
        floor=3.3,
        ceiling=44657.4,
    )


@dataclass
class WarehouseCreditRequestView:
    """How screens and exports show a warehouse credit request."""

    code: str
    label: str
    description_text: str
    grace_days: str
    cost: str
    notes: str
    summary: str
    expires_at: str
    visible: str
    status_label: str


def to_warehouse_credit_request_view(item: WarehouseCreditRequest) -> WarehouseCreditRequestView:
    return WarehouseCreditRequestView(
        code=item.code,
        label=item.label,
        description_text=item.description,
        grace_days=str(item.grace_days),
        cost=format(item.cost, ".2f"),
        notes=item.notes,
        summary=truncate(item.summary, 120),
        expires_at=str(item.expires_at),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_request_views(items: list[WarehouseCreditRequest]) -> list[WarehouseCreditRequestView]:
    views: list[WarehouseCreditRequestView] = []
    for item in items:
        views.append(to_warehouse_credit_request_view(item))
    return views


def sum_warehouse_credit_request_view(view: WarehouseCreditRequestView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_cost = float(view.cost)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_grace_days) + parsed_cost + float(parsed_expires_at)


@dataclass
class WarehouseCreditRequestReport:
    """Totals of warehouse credit requests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_warehouse_credit_request_report(
    title: str,
    items: list[WarehouseCreditRequest],
    clock: Clock,
) -> WarehouseCreditRequestReport:
    groups: dict[str, list[WarehouseCreditRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return WarehouseCreditRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_warehouse_credit_request(score: float) -> str:
    """Names the band a warehouse credit request score falls in."""
    if score < 5.3:
        return "high"
    if score < 10.6:
        return "ok"
    if score < 23.2:
        return "critical"
    return "elevated"


def merge_warehouse_credit_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_warehouse_credit_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_regional_chargeback_summaries_for_request(items: list[RegionalChargebackSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_warehouse_credit_requests_from_summary(
    items: list[RegionalChargebackSummary],
) -> list[WarehouseCreditRequest]:
    out: list[WarehouseCreditRequest] = []
    for item in items:
        derived = new_warehouse_credit_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_warehouse_credit_request(item: WarehouseCreditRequest) -> float:
    return chargeback_baseline_weight(4, True)


def summarize_pending_warehouse_credit_policies_for_request(
    items: list[PendingWarehouseCreditPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_warehouse_credit_requests_from_policy(
    items: list[PendingWarehouseCreditPolicy],
) -> list[WarehouseCreditRequest]:
    out: list[WarehouseCreditRequest] = []
    for item in items:
        derived = new_warehouse_credit_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_warehouse_credit_request(item: WarehouseCreditRequest) -> str:
    return adaptive_warehouse_credit_baseline_bucket(item.net_total())
