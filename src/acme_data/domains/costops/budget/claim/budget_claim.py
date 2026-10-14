"""Budget claims: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BudgetClaimStatus(StrEnum):
    """Where a budget claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetClaim:
    """A budget claim. Its code is unique within a tenant."""

    code: str
    label: str
    expires_at: int
    capacity: int
    pinned: bool
    created_at: int
    accuracy: float
    freshness_hours: int
    amount: float
    status: BudgetClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetClaimStatus) -> bool:
        match self.status:
            case BudgetClaimStatus.NEW:
                match next_:
                    case BudgetClaimStatus.FAILED:
                        return True
                return False
            case BudgetClaimStatus.QUEUED:
                return next_ == BudgetClaimStatus.FAILED
            case BudgetClaimStatus.RUNNING:
                match next_:
                    case BudgetClaimStatus.FAILED:
                        return True
                return False
            case BudgetClaimStatus.DONE:
                match next_:
                    case BudgetClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.created_at) - self.amount, 2)

    def copy(self) -> BudgetClaim:
        return BudgetClaim(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            capacity=self.capacity,
            pinned=self.pinned,
            created_at=self.created_at,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_budget_claim(code: str, label: str) -> BudgetClaim:
    """Starts a budget claim in status new."""
    return BudgetClaim(
        code=code,
        label=label,
        expires_at=0,
        capacity=0,
        pinned=False,
        created_at=0,
        accuracy=0.0,
        freshness_hours=0,
        amount=0.0,
        status=BudgetClaimStatus.NEW,
    )


class BudgetClaimRule(Protocol):
    """A rule a budget claim must pass. Check returns its problems, or none."""

    def check(self, item: BudgetClaim) -> list[str]: ...


@dataclass
class BudgetClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: BudgetClaim) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetClaimCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetClaim) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetClaimAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BudgetClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class BudgetClaimValidator:
    """Runs every rule of a budget claim."""

    rules: list[BudgetClaimRule]

    def validate(self, item: BudgetClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_claim_validator() -> BudgetClaimValidator:
    return BudgetClaimValidator(
        rules=[BudgetClaimCapacityRangeRule(min=255, max=86400), BudgetClaimCreatedAtRangeRule(min=64, max=120), BudgetClaimAllowedLabelRule(allowed=["seasonal", "strict"])],
    )


class BudgetClaimFactor(Protocol):
    """One step of the budget claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetClaim, value: float) -> float: ...


@dataclass
class PercentBudgetClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBudgetClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBudgetClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BudgetClaimAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: BudgetClaim, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class LabelBudgetClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BudgetClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetClaimEngine:
    """Runs the budget claim steps in order and keeps a trace of each."""

    steps: list[BudgetClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetClaim) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_claim_engine() -> BudgetClaimEngine:
    return BudgetClaimEngine(
        steps=[PercentBudgetClaimAdjuster(percent=-12.8), TieredBudgetClaimAdjuster(bounds=[27.0, 2537.0, 3819.0, 5065.0], rates=[0.89, 1.03, 1.12, 0.92]), MinimumBudgetClaimAdjuster(minimum=18.1), BudgetClaimAmountOffsetAdjuster(weight=1.77), LabelBudgetClaimAdjuster(factors={"central": 0.96, "retail": 1.39, "north": 1.24})],
        trace=[],
        floor=5.0,
        ceiling=15597.3,
    )


@dataclass
class BudgetClaimReport:
    """Totals of budget claims by label."""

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


def build_budget_claim_report(title: str, items: list[BudgetClaim], clock: Clock) -> BudgetClaimReport:
    groups: dict[str, list[BudgetClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return BudgetClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def budget_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
