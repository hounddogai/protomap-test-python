"""Rolling budget variances: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.pending_cost_allocation.lenient_query_cost_agreement import (
    LenientQueryCostAgreement,
)
from acme_data.domains.costops.query_cost.pending_cost_allocation.regional_query_cost_allocation import (
    regional_query_cost_allocation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingBudgetVarianceStatus(StrEnum):
    """Where a rolling budget variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingBudgetVariance:
    """A rolling budget variance as the budget team keeps it."""

    code: str
    label: str
    column: str
    duration_minutes: int
    visible: bool
    channel: str
    attributes: dict[str, str]
    margin: float
    active: bool
    version: int
    unit: str
    status: RollingBudgetVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBudgetVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingBudgetVarianceStatus) -> bool:
        match self.status:
            case RollingBudgetVarianceStatus.CREATED:
                match next_:
                    case RollingBudgetVarianceStatus.VALIDATED | RollingBudgetVarianceStatus.RETIRED:
                        return True
                return False
            case RollingBudgetVarianceStatus.VALIDATED:
                return next_ == RollingBudgetVarianceStatus.PUBLISHED or next_ == RollingBudgetVarianceStatus.RETIRED
            case RollingBudgetVarianceStatus.PUBLISHED:
                return next_ == RollingBudgetVarianceStatus.RETIRED
        return False

    def move_to(self, next_: RollingBudgetVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling budget variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(self.margin + float(self.version), 2)

    def copy(self) -> RollingBudgetVariance:
        return RollingBudgetVariance(
            code=self.code,
            label=self.label,
            column=self.column,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            channel=self.channel,
            attributes=self.attributes,
            margin=self.margin,
            active=self.active,
            version=self.version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_budget_variance(code: str, label: str) -> RollingBudgetVariance:
    """Starts a rolling budget variance in status created."""
    return RollingBudgetVariance(
        code=code,
        label=label,
        column="",
        duration_minutes=0,
        visible=False,
        channel="",
        attributes={},
        margin=0.0,
        active=False,
        version=0,
        unit="",
        status=RollingBudgetVarianceStatus.CREATED,
    )


class RollingBudgetVarianceAdjuster(Protocol):
    """One step of the rolling budget variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingBudgetVariance, value: float) -> float: ...


@dataclass
class CapRollingBudgetVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingBudgetVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingBudgetVarianceMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: RollingBudgetVariance, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class TieredRollingBudgetVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingBudgetVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingBudgetVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingBudgetVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingBudgetVarianceEngine:
    """Runs the rolling budget variance steps in order and keeps a trace of each."""

    steps: list[RollingBudgetVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingBudgetVariance) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingBudgetVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_budget_variance_engine() -> RollingBudgetVarianceEngine:
    return RollingBudgetVarianceEngine(
        steps=[CapRollingBudgetVarianceAdjuster(cap=18848.0), RollingBudgetVarianceMarginOffsetAdjuster(weight=1.08), TieredRollingBudgetVarianceAdjuster(bounds=[6800.0, 7294.0, 7964.0, 9160.0], rates=[1.0, 1.18, 1.04, 1.04]), RoundingRollingBudgetVarianceAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=60330.2,
    )


@dataclass
class RollingBudgetVarianceReport:
    """Totals of rolling budget variances by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_rolling_budget_variance_report(
    title: str,
    items: list[RollingBudgetVariance],
    clock: Clock,
) -> RollingBudgetVarianceReport:
    groups: dict[str, list[RollingBudgetVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingBudgetVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RollingBudgetVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_budget_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_budget_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_lenient_query_cost_agreements_for_variance(
    items: list[LenientQueryCostAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_rolling_budget_variances_from_agreement(
    items: list[LenientQueryCostAgreement],
) -> list[RollingBudgetVariance]:
    out: list[RollingBudgetVariance] = []
    for item in items:
        derived = new_rolling_budget_variance(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_rolling_budget_variance(item: RollingBudgetVariance) -> float:
    return regional_query_cost_allocation_weight(8, True)
