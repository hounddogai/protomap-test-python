"""Strict query cost allocations: the record, its calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.rule.manual_warehouse_credit_window import (
    normalize_manual_warehouse_credit_window_code,
)
from acme_data.domains.costops.warehouse_credit.rule.primary_warehouse_credit_rule import PrimaryWarehouseCreditRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryCostAllocationStatus(StrEnum):
    """Where a strict query cost allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictQueryCostAllocation:
    """The record of a strict query cost allocation and its current status."""

    code: str
    title: str
    minimum: float
    sequence: int
    dataset_id: str
    watermark: int
    status: StrictQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryCostAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryCostAllocationStatus) -> bool:
        match self.status:
            case StrictQueryCostAllocationStatus.OPEN:
                return next_ == StrictQueryCostAllocationStatus.REOPENED
            case StrictQueryCostAllocationStatus.IN_REVIEW:
                return next_ == StrictQueryCostAllocationStatus.ARCHIVED
            case StrictQueryCostAllocationStatus.RESOLVED:
                match next_:
                    case StrictQueryCostAllocationStatus.REOPENED | StrictQueryCostAllocationStatus.ARCHIVED:
                        return True
                return False
            case StrictQueryCostAllocationStatus.REOPENED:
                match next_:
                    case StrictQueryCostAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict query cost allocation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.sequence) + self.minimum, 2)

    def copy(self) -> StrictQueryCostAllocation:
        return StrictQueryCostAllocation(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            sequence=self.sequence,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_query_cost_allocation(code: str, title: str) -> StrictQueryCostAllocation:
    """Starts a strict query cost allocation in status open."""
    return StrictQueryCostAllocation(
        code=code,
        title=title,
        minimum=0.0,
        sequence=0,
        dataset_id="",
        watermark=0,
        status=StrictQueryCostAllocationStatus.OPEN,
    )


class StrictQueryCostAllocationAdjuster(Protocol):
    """One step of the strict query cost allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryCostAllocation, value: float) -> float: ...


@dataclass
class PercentStrictQueryCostAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictQueryCostAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleStrictQueryCostAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictQueryCostAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictQueryCostAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictQueryCostAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictQueryCostAllocationEngine:
    """Runs the strict query cost allocation steps in order and keeps a trace of each."""

    steps: list[StrictQueryCostAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictQueryCostAllocation) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictQueryCostAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_query_cost_allocation_engine() -> StrictQueryCostAllocationEngine:
    return StrictQueryCostAllocationEngine(
        steps=[PercentStrictQueryCostAllocationAdjuster(percent=3.8), TitleStrictQueryCostAllocationAdjuster(factors={"online": 1.36}), TieredStrictQueryCostAllocationAdjuster(bounds=[1397.0, 3847.0, 5808.0, 9699.0], rates=[0.89, 1.14, 1.04, 1.07])],
        trace=[],
        floor=4.0,
        ceiling=54962.9,
    )


@dataclass
class StrictQueryCostAllocationReport:
    """Totals of strict query cost allocations by title."""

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


def build_strict_query_cost_allocation_report(
    title: str,
    items: list[StrictQueryCostAllocation],
    clock: Clock,
) -> StrictQueryCostAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictQueryCostAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_query_cost_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_strict_query_cost_allocation(score: float) -> str:
    """Names the band a strict query cost allocation score falls in."""
    if score < 46.5:
        return "low"
    if score < 69.0:
        return "minimal"
    return "medium"


def merge_strict_query_cost_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_query_cost_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_warehouse_credit_rules_for_allocation(
    items: list[PrimaryWarehouseCreditRule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_strict_query_cost_allocations_from_rule(
    items: list[PrimaryWarehouseCreditRule],
) -> list[StrictQueryCostAllocation]:
    out: list[StrictQueryCostAllocation] = []
    for item in items:
        derived = new_strict_query_cost_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_strict_query_cost_allocation(item: StrictQueryCostAllocation) -> str:
    return normalize_manual_warehouse_credit_window_code(item.code)
