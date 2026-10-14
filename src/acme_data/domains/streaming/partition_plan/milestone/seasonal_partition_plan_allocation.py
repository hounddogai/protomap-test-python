"""Seasonal partition plan allocations: the record, its validation rules, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalPartitionPlanAllocationStatus(StrEnum):
    """Where a seasonal partition plan allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalPartitionPlanAllocation:
    """A seasonal partition plan allocation. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    starts_at: int
    title: str
    status: SeasonalPartitionPlanAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPartitionPlanAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalPartitionPlanAllocationStatus) -> bool:
        match self.status:
            case SeasonalPartitionPlanAllocationStatus.PROPOSED:
                match next_:
                    case SeasonalPartitionPlanAllocationStatus.APPROVED:
                        return True
                return False
            case SeasonalPartitionPlanAllocationStatus.APPROVED:
                return next_ == SeasonalPartitionPlanAllocationStatus.REJECTED or next_ == SeasonalPartitionPlanAllocationStatus.WITHDRAWN
            case SeasonalPartitionPlanAllocationStatus.REJECTED:
                return next_ == SeasonalPartitionPlanAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalPartitionPlanAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal partition plan allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> SeasonalPartitionPlanAllocation:
        return SeasonalPartitionPlanAllocation(
            code=self.code,
            name=self.name,
            visible=self.visible,
            starts_at=self.starts_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_partition_plan_allocation(code: str, name: str) -> SeasonalPartitionPlanAllocation:
    """Starts a seasonal partition plan allocation in status proposed."""
    return SeasonalPartitionPlanAllocation(
        code=code,
        name=name,
        visible=False,
        starts_at=0,
        title="",
        status=SeasonalPartitionPlanAllocationStatus.PROPOSED,
    )


class SeasonalPartitionPlanAllocationRule(Protocol):
    """A rule a seasonal partition plan allocation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPartitionPlanAllocation) -> list[str]: ...


@dataclass
class SeasonalPartitionPlanAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalPartitionPlanAllocation) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPartitionPlanAllocationAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalPartitionPlanAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class SeasonalPartitionPlanAllocationTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalPartitionPlanAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPartitionPlanAllocationValidator:
    """Runs every rule of a seasonal partition plan allocation."""

    rules: list[SeasonalPartitionPlanAllocationRule]

    def validate(self, item: SeasonalPartitionPlanAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalPartitionPlanAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPartitionPlanAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_partition_plan_allocation_validator() -> SeasonalPartitionPlanAllocationValidator:
    return SeasonalPartitionPlanAllocationValidator(
        rules=[SeasonalPartitionPlanAllocationStartsAtRangeRule(min=80, max=255), SeasonalPartitionPlanAllocationAllowedNameRule(allowed=[]), SeasonalPartitionPlanAllocationTitleLengthRule(max_length=16)],
    )


class SeasonalPartitionPlanAllocationFactor(Protocol):
    """One step of the seasonal partition plan allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPartitionPlanAllocation, value: float) -> float: ...


@dataclass
class FlaggedSeasonalPartitionPlanAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalPartitionPlanAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalPartitionPlanAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalPartitionPlanAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalPartitionPlanAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPartitionPlanAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalPartitionPlanAllocationEngine:
    """Runs the seasonal partition plan allocation steps in order and keeps a trace of each."""

    steps: list[SeasonalPartitionPlanAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalPartitionPlanAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalPartitionPlanAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_partition_plan_allocation_engine(flags: Registry) -> SeasonalPartitionPlanAllocationEngine:
    return SeasonalPartitionPlanAllocationEngine(
        steps=[FlaggedSeasonalPartitionPlanAllocationAdjuster(flags=flags, flag="seasonal-partition-plan-allocation-seasonal", percent=7.9), RoundingSeasonalPartitionPlanAllocationAdjuster(step=0.5), CapSeasonalPartitionPlanAllocationAdjuster(cap=30992.0)],
        trace=[],
        floor=0.1,
        ceiling=19085.8,
    )


@dataclass
class SeasonalPartitionPlanAllocationView:
    """How screens and exports show a seasonal partition plan allocation."""

    code: str
    name: str
    visible: str
    starts_at: str
    title: str
    status_label: str


def to_seasonal_partition_plan_allocation_view(
    item: SeasonalPartitionPlanAllocation,
) -> SeasonalPartitionPlanAllocationView:
    return SeasonalPartitionPlanAllocationView(
        code=item.code,
        name=item.name,
        visible=f"{item.visible}",
        starts_at=str(item.starts_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_partition_plan_allocation_views(
    items: list[SeasonalPartitionPlanAllocation],
) -> list[SeasonalPartitionPlanAllocationView]:
    views: list[SeasonalPartitionPlanAllocationView] = []
    for item in items:
        views.append(to_seasonal_partition_plan_allocation_view(item))
    return views


def sum_seasonal_partition_plan_allocation_view(view: SeasonalPartitionPlanAllocationView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class SeasonalPartitionPlanAllocationReport:
    """Totals of seasonal partition plan allocations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_seasonal_partition_plan_allocation_report(
    title: str,
    items: list[SeasonalPartitionPlanAllocation],
    clock: Clock,
) -> SeasonalPartitionPlanAllocationReport:
    groups: dict[str, list[SeasonalPartitionPlanAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalPartitionPlanAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalPartitionPlanAllocationReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def probe_seasonal_partition_plan_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-partition-plan-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_partition_plan_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72301.0:
            break
        spent += amount
        accepted += 1
    return accepted
