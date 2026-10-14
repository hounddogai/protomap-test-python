"""Seasonal analysis allocations: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.pending_analysis_review import (
    normalize_pending_analysis_review_code,
)
from acme_data.domains.experimentation.analysis.tiered_analysis_notice.regional_analysis_plan import (
    RegionalAnalysisPlan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAnalysisAllocationStatus(StrEnum):
    """Where a seasonal analysis allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalAnalysisAllocation:
    """The record of a seasonal analysis allocation and its current status."""

    code: str
    name: str
    limit: int
    ceiling: float
    starts_at: int
    owner_team: str
    threshold: float
    status: SeasonalAnalysisAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAnalysisAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAnalysisAllocationStatus) -> bool:
        match self.status:
            case SeasonalAnalysisAllocationStatus.CREATED:
                return next_ == SeasonalAnalysisAllocationStatus.VALIDATED or next_ == SeasonalAnalysisAllocationStatus.PUBLISHED
            case SeasonalAnalysisAllocationStatus.VALIDATED:
                return next_ == SeasonalAnalysisAllocationStatus.RETIRED
            case SeasonalAnalysisAllocationStatus.PUBLISHED:
                return next_ == SeasonalAnalysisAllocationStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalAnalysisAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal analysis allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.limit) - float(self.starts_at), 2)

    def copy(self) -> SeasonalAnalysisAllocation:
        return SeasonalAnalysisAllocation(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ceiling=self.ceiling,
            starts_at=self.starts_at,
            owner_team=self.owner_team,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_analysis_allocation(code: str, name: str) -> SeasonalAnalysisAllocation:
    """Starts a seasonal analysis allocation in status created."""
    return SeasonalAnalysisAllocation(
        code=code,
        name=name,
        limit=0,
        ceiling=0.0,
        starts_at=0,
        owner_team="",
        threshold=0.0,
        status=SeasonalAnalysisAllocationStatus.CREATED,
    )


class SeasonalAnalysisAllocationRule(Protocol):
    """A rule a seasonal analysis allocation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAnalysisAllocation) -> list[str]: ...


@dataclass
class SeasonalAnalysisAllocationThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalAnalysisAllocation) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalAnalysisAllocationCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalAnalysisAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalAnalysisAllocationLimitRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalAnalysisAllocation) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class SeasonalAnalysisAllocationValidator:
    """Runs every rule of a seasonal analysis allocation."""

    rules: list[SeasonalAnalysisAllocationRule]

    def validate(self, item: SeasonalAnalysisAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalAnalysisAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAnalysisAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_analysis_allocation_validator() -> SeasonalAnalysisAllocationValidator:
    return SeasonalAnalysisAllocationValidator(
        rules=[SeasonalAnalysisAllocationThresholdRangeRule(min=0.1, max=432.3), SeasonalAnalysisAllocationCodePrefixRule(prefix="X"), SeasonalAnalysisAllocationLimitRangeRule(min=255, max=3600)],
    )


class SeasonalAnalysisAllocationModifier(Protocol):
    """One step of the seasonal analysis allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAnalysisAllocation, value: float) -> float: ...


@dataclass
class CapSeasonalAnalysisAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalAnalysisAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalAnalysisAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalAnalysisAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamSeasonalAnalysisAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: SeasonalAnalysisAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalAnalysisAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalAnalysisAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalAnalysisAllocationEngine:
    """Runs the seasonal analysis allocation steps in order and keeps a trace of each."""

    steps: list[SeasonalAnalysisAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalAnalysisAllocation) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[SeasonalAnalysisAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_analysis_allocation_engine() -> SeasonalAnalysisAllocationEngine:
    return SeasonalAnalysisAllocationEngine(
        steps=[CapSeasonalAnalysisAllocationAdjuster(cap=26557.0), TieredSeasonalAnalysisAllocationAdjuster(bounds=[2642.0, 3199.0, 8118.0, 8419.0], rates=[1.01, 1.05, 1.07, 0.95]), OwnerTeamSeasonalAnalysisAllocationAdjuster(factors={"retail": 1.11, "east": 0.99}), PercentSeasonalAnalysisAllocationAdjuster(percent=-14.2)],
        trace=[],
        floor=2.8,
        ceiling=3481.9,
    )


@dataclass
class SeasonalAnalysisAllocationReport:
    """Totals of seasonal analysis allocations by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_seasonal_analysis_allocation_report(
    title: str,
    items: list[SeasonalAnalysisAllocation],
    clock: Clock,
) -> SeasonalAnalysisAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalAnalysisAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_analysis_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95174.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95174.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_analysis_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-analysis-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_analysis_allocation_code(code: str) -> str:
    """Puts a seasonal analysis allocation code in its canonical SAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAA-"):
        return clean
    return f"SAA-{clean.replace(' ', '-')}"


def seasonal_analysis_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_analysis_plans_for_allocation(items: list[RegionalAnalysisPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_analysis_allocations_from_plan(
    items: list[RegionalAnalysisPlan],
) -> list[SeasonalAnalysisAllocation]:
    out: list[SeasonalAnalysisAllocation] = []
    for item in items:
        derived = new_seasonal_analysis_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_seasonal_analysis_allocation(item: SeasonalAnalysisAllocation) -> str:
    return normalize_pending_analysis_review_code(item.code)
