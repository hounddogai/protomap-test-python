"""Primary masking rule budgets: the record, its calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryMaskingRuleBudgetStatus(StrEnum):
    """Where a primary masking rule budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryMaskingRuleBudget:
    """One primary masking rule budget, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    cost: float
    weight: float
    segment: str
    ends_at: int
    quantity: int
    created_at: int
    minimum: float
    status: PrimaryMaskingRuleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMaskingRuleBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMaskingRuleBudgetStatus) -> bool:
        match self.status:
            case PrimaryMaskingRuleBudgetStatus.NEW:
                return next_ == PrimaryMaskingRuleBudgetStatus.RUNNING
            case PrimaryMaskingRuleBudgetStatus.QUEUED:
                match next_:
                    case PrimaryMaskingRuleBudgetStatus.FAILED:
                        return True
                return False
            case PrimaryMaskingRuleBudgetStatus.RUNNING:
                match next_:
                    case PrimaryMaskingRuleBudgetStatus.DONE | PrimaryMaskingRuleBudgetStatus.FAILED:
                        return True
                return False
            case PrimaryMaskingRuleBudgetStatus.DONE:
                match next_:
                    case PrimaryMaskingRuleBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMaskingRuleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary masking rule budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.created_at) + float(self.retries), 2)

    def copy(self) -> PrimaryMaskingRuleBudget:
        return PrimaryMaskingRuleBudget(
            code=self.code,
            label=self.label,
            retries=self.retries,
            cost=self.cost,
            weight=self.weight,
            segment=self.segment,
            ends_at=self.ends_at,
            quantity=self.quantity,
            created_at=self.created_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_masking_rule_budget(code: str, label: str) -> PrimaryMaskingRuleBudget:
    """Starts a primary masking rule budget in status new."""
    return PrimaryMaskingRuleBudget(
        code=code,
        label=label,
        retries=0,
        cost=0.0,
        weight=0.0,
        segment="",
        ends_at=0,
        quantity=0,
        created_at=0,
        minimum=0.0,
        status=PrimaryMaskingRuleBudgetStatus.NEW,
    )


class PrimaryMaskingRuleBudgetAdjuster(Protocol):
    """One step of the primary masking rule budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMaskingRuleBudget, value: float) -> float: ...


@dataclass
class SegmentPrimaryMaskingRuleBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryMaskingRuleBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryMaskingRuleBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMaskingRuleBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryMaskingRuleBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMaskingRuleBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryMaskingRuleBudgetEngine:
    """Runs the primary masking rule budget steps in order and keeps a trace of each."""

    steps: list[PrimaryMaskingRuleBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryMaskingRuleBudget) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryMaskingRuleBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_masking_rule_budget_engine() -> PrimaryMaskingRuleBudgetEngine:
    return PrimaryMaskingRuleBudgetEngine(
        steps=[SegmentPrimaryMaskingRuleBudgetAdjuster(factors={"online": 1.03, "east": 1.35}), MinimumPrimaryMaskingRuleBudgetAdjuster(minimum=37.0), TieredPrimaryMaskingRuleBudgetAdjuster(bounds=[2254.0, 6164.0], rates=[1.13, 0.81])],
        trace=[],
        floor=1.9,
        ceiling=38804.4,
    )


@dataclass
class PrimaryMaskingRuleBudgetReport:
    """Totals of primary masking rule budgets by segment."""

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


def build_primary_masking_rule_budget_report(
    title: str,
    items: list[PrimaryMaskingRuleBudget],
    clock: Clock,
) -> PrimaryMaskingRuleBudgetReport:
    groups: dict[str, list[PrimaryMaskingRuleBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMaskingRuleBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PrimaryMaskingRuleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_masking_rule_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-masking-rule-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_masking_rule_budget_code(code: str) -> str:
    """Puts a primary masking rule budget code in its canonical PMRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMRB-"):
        return clean
    return f"PMRB-{clean.replace(' ', '-')}"
