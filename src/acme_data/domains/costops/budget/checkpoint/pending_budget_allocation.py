"""Pending budget allocations: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingBudgetAllocationStatus(StrEnum):
    """Where a pending budget allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingBudgetAllocation:
    """A pending budget allocation as the budget team keeps it."""

    code: str
    title: str
    sample_rate: float
    notes: str
    capacity: int
    budget: float
    status: PendingBudgetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBudgetAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingBudgetAllocationStatus) -> bool:
        match self.status:
            case PendingBudgetAllocationStatus.REQUESTED:
                match next_:
                    case PendingBudgetAllocationStatus.REVOKED | PendingBudgetAllocationStatus.EXPIRED:
                        return True
                return False
            case PendingBudgetAllocationStatus.GRANTED:
                match next_:
                    case PendingBudgetAllocationStatus.REVOKED | PendingBudgetAllocationStatus.EXPIRED:
                        return True
                return False
            case PendingBudgetAllocationStatus.REVOKED:
                match next_:
                    case PendingBudgetAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingBudgetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending budget allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.capacity) - self.budget, 2)

    def copy(self) -> PendingBudgetAllocation:
        return PendingBudgetAllocation(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            notes=self.notes,
            capacity=self.capacity,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_budget_allocation(code: str, title: str) -> PendingBudgetAllocation:
    """Starts a pending budget allocation in status requested."""
    return PendingBudgetAllocation(
        code=code,
        title=title,
        sample_rate=0.0,
        notes="",
        capacity=0,
        budget=0.0,
        status=PendingBudgetAllocationStatus.REQUESTED,
    )


class PendingBudgetAllocationRule(Protocol):
    """A rule a pending budget allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingBudgetAllocation) -> list[str]: ...


@dataclass
class PendingBudgetAllocationRequiredTitleRule:
    message: str

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingBudgetAllocationCodePrefixRule:
    prefix: str

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingBudgetAllocationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PendingBudgetAllocationAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class PendingBudgetAllocationRequiredCodeRule:
    message: str

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingBudgetAllocationTitleLengthRule:
    max_length: int

    def check(self, item: PendingBudgetAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingBudgetAllocationValidator:
    """Runs every rule of a pending budget allocation."""

    rules: list[PendingBudgetAllocationRule]

    def validate(self, item: PendingBudgetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingBudgetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingBudgetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_budget_allocation_validator() -> PendingBudgetAllocationValidator:
    return PendingBudgetAllocationValidator(
        rules=[PendingBudgetAllocationRequiredTitleRule(message="pending budget allocation needs an entry"), PendingBudgetAllocationCodePrefixRule(prefix="Q"), PendingBudgetAllocationSampleRateRangeRule(min=3.7, max=3282.9), PendingBudgetAllocationAllowedTitleRule(allowed=["scheduled", "global"]), PendingBudgetAllocationRequiredCodeRule(message="pending budget allocation needs a value"), PendingBudgetAllocationTitleLengthRule(max_length=1000)],
    )


class PendingBudgetAllocationFactor(Protocol):
    """One step of the pending budget allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingBudgetAllocation, value: float) -> float: ...


@dataclass
class CapPendingBudgetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingBudgetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingBudgetAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingBudgetAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPendingBudgetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingBudgetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingBudgetAllocationEngine:
    """Runs the pending budget allocation steps in order and keeps a trace of each."""

    steps: list[PendingBudgetAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingBudgetAllocation) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingBudgetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_budget_allocation_engine(flags: Registry) -> PendingBudgetAllocationEngine:
    return PendingBudgetAllocationEngine(
        steps=[CapPendingBudgetAllocationAdjuster(cap=31843.0), TieredPendingBudgetAllocationAdjuster(bounds=[2781.0, 5428.0, 6773.0], rates=[1.1, 1.0, 0.91]), FlaggedPendingBudgetAllocationAdjuster(flags=flags, flag="pending-budget-allocation-adaptive", percent=-6.1)],
        trace=[],
        floor=4.2,
        ceiling=61525.0,
    )


@dataclass
class PendingBudgetAllocationView:
    """How screens and exports show a pending budget allocation."""

    code_text: str
    title: str
    sample_rate: str
    notes: str
    capacity: str
    budget: str
    status_label: str


def to_pending_budget_allocation_view(item: PendingBudgetAllocation) -> PendingBudgetAllocationView:
    return PendingBudgetAllocationView(
        code_text=item.code,
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        notes=item.notes,
        capacity=str(item.capacity),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_budget_allocation_views(items: list[PendingBudgetAllocation]) -> list[PendingBudgetAllocationView]:
    views: list[PendingBudgetAllocationView] = []
    for item in items:
        views.append(to_pending_budget_allocation_view(item))
    return views


def sum_pending_budget_allocation_view(view: PendingBudgetAllocationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_capacity = int(view.capacity)
    parsed_budget = float(view.budget)
    return parsed_sample_rate + float(parsed_capacity) + parsed_budget


@dataclass
class PendingBudgetAllocationReport:
    """Totals of pending budget allocations by title."""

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


def build_pending_budget_allocation_report(
    title: str,
    items: list[PendingBudgetAllocation],
    clock: Clock,
) -> PendingBudgetAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingBudgetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_budget_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_pending_budget_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
