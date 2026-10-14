"""Regional query cost allocations: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_proposal.strict_warehouse_credit_proposal import (
    StrictWarehouseCreditProposal,
    normalize_strict_warehouse_credit_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalQueryCostAllocationStatus(StrEnum):
    """Where a regional query cost allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalQueryCostAllocation:
    """The record of a regional query cost allocation and its current status."""

    code: str
    label: str
    column: str
    segment: str
    created_at: int
    status: RegionalQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryCostAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryCostAllocationStatus) -> bool:
        match self.status:
            case RegionalQueryCostAllocationStatus.NEW:
                return next_ == RegionalQueryCostAllocationStatus.DONE
            case RegionalQueryCostAllocationStatus.QUEUED:
                return next_ == RegionalQueryCostAllocationStatus.RUNNING
            case RegionalQueryCostAllocationStatus.RUNNING:
                match next_:
                    case RegionalQueryCostAllocationStatus.FAILED:
                        return True
                return False
            case RegionalQueryCostAllocationStatus.DONE:
                return next_ == RegionalQueryCostAllocationStatus.FAILED
        return False

    def move_to(self, next_: RegionalQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional query cost allocation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> RegionalQueryCostAllocation:
        return RegionalQueryCostAllocation(
            code=self.code,
            label=self.label,
            column=self.column,
            segment=self.segment,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_query_cost_allocation(code: str, label: str) -> RegionalQueryCostAllocation:
    """Starts a regional query cost allocation in status new."""
    return RegionalQueryCostAllocation(
        code=code,
        label=label,
        column="",
        segment="",
        created_at=0,
        status=RegionalQueryCostAllocationStatus.NEW,
    )


class RegionalQueryCostAllocationRule(Protocol):
    """A rule a regional query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryCostAllocation) -> list[str]: ...


@dataclass
class RegionalQueryCostAllocationSegmentLengthRule:
    max_length: int

    def check(self, item: RegionalQueryCostAllocation) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryCostAllocationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalQueryCostAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalQueryCostAllocationRequiredCodeRule:
    message: str

    def check(self, item: RegionalQueryCostAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryCostAllocationRequiredSegmentRule:
    message: str

    def check(self, item: RegionalQueryCostAllocation) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryCostAllocationValidator:
    """Runs every rule of a regional query cost allocation."""

    rules: list[RegionalQueryCostAllocationRule]

    def validate(self, item: RegionalQueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_cost_allocation_validator() -> RegionalQueryCostAllocationValidator:
    return RegionalQueryCostAllocationValidator(
        rules=[RegionalQueryCostAllocationSegmentLengthRule(max_length=80), RegionalQueryCostAllocationCodePrefixRule(prefix="REF"), RegionalQueryCostAllocationRequiredCodeRule(message="regional query cost allocation needs this field"), RegionalQueryCostAllocationRequiredSegmentRule(message="regional query cost allocation needs this field")],
    )


@dataclass
class RegionalQueryCostAllocationView:
    """How screens and exports show a regional query cost allocation."""

    code: str
    label: str
    column: str
    segment: str
    created_at: str
    status_label: str


def to_regional_query_cost_allocation_view(item: RegionalQueryCostAllocation) -> RegionalQueryCostAllocationView:
    return RegionalQueryCostAllocationView(
        code=item.code,
        label=item.label,
        column=truncate(item.column, 120),
        segment=item.segment,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_cost_allocation_views(
    items: list[RegionalQueryCostAllocation],
) -> list[RegionalQueryCostAllocationView]:
    views: list[RegionalQueryCostAllocationView] = []
    for item in items:
        views.append(to_regional_query_cost_allocation_view(item))
    return views


def sum_regional_query_cost_allocation_view(view: RegionalQueryCostAllocationView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class RegionalQueryCostAllocationReport:
    """Totals of regional query cost allocations by segment."""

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


def build_regional_query_cost_allocation_report(
    title: str,
    items: list[RegionalQueryCostAllocation],
    clock: Clock,
) -> RegionalQueryCostAllocationReport:
    groups: dict[str, list[RegionalQueryCostAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalQueryCostAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RegionalQueryCostAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_query_cost_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_regional_query_cost_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_query_cost_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-cost-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_query_cost_allocation_code(code: str) -> str:
    """Puts a regional query cost allocation code in its canonical RQCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQCA-"):
        return clean
    return f"RQCA-{clean.replace(' ', '-')}"


def summarize_strict_warehouse_credit_proposals_for_allocation(
    items: list[StrictWarehouseCreditProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_regional_query_cost_allocations_from_proposal(
    items: list[StrictWarehouseCreditProposal],
) -> list[RegionalQueryCostAllocation]:
    out: list[RegionalQueryCostAllocation] = []
    for item in items:
        derived = new_regional_query_cost_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_regional_query_cost_allocation(item: RegionalQueryCostAllocation) -> str:
    return normalize_strict_warehouse_credit_proposal_code(item.code)
