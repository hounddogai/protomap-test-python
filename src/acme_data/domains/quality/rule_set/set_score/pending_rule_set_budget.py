"""Pending rule set budgets: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingRuleSetBudgetStatus(StrEnum):
    """Where a pending rule set budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingRuleSetBudget:
    """A pending rule set budget. Its code is unique within a tenant."""

    code: str
    label: str
    category: str
    freshness_hours: int
    priority: int
    owner_id: str
    updated_at: int
    discount: float
    ratio: float
    status: PendingRuleSetBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRuleSetBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingRuleSetBudgetStatus) -> bool:
        match self.status:
            case PendingRuleSetBudgetStatus.PLANNED:
                match next_:
                    case PendingRuleSetBudgetStatus.IN_PROGRESS | PendingRuleSetBudgetStatus.CANCELLED:
                        return True
                return False
            case PendingRuleSetBudgetStatus.SCHEDULED:
                match next_:
                    case PendingRuleSetBudgetStatus.IN_PROGRESS | PendingRuleSetBudgetStatus.CANCELLED:
                        return True
                return False
            case PendingRuleSetBudgetStatus.IN_PROGRESS:
                return next_ == PendingRuleSetBudgetStatus.CANCELLED
            case PendingRuleSetBudgetStatus.COMPLETED:
                match next_:
                    case PendingRuleSetBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRuleSetBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rule set budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending rule set budget'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.priority) * self.discount, 2)

    def copy(self) -> PendingRuleSetBudget:
        return PendingRuleSetBudget(
            code=self.code,
            label=self.label,
            category=self.category,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            discount=self.discount,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_rule_set_budget(code: str, label: str) -> PendingRuleSetBudget:
    """Starts a pending rule set budget in status planned."""
    return PendingRuleSetBudget(
        code=code,
        label=label,
        category="",
        freshness_hours=0,
        priority=0,
        owner_id="",
        updated_at=0,
        discount=0.0,
        ratio=0.0,
        status=PendingRuleSetBudgetStatus.PLANNED,
    )


class PendingRuleSetBudgetRule(Protocol):
    """A rule a pending rule set budget must pass. Check returns its problems, or none."""

    def check(self, item: PendingRuleSetBudget) -> list[str]: ...


@dataclass
class PendingRuleSetBudgetPriorityRangeRule:
    min: int
    max: int

    def check(self, item: PendingRuleSetBudget) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRuleSetBudgetCodeLengthRule:
    max_length: int

    def check(self, item: PendingRuleSetBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRuleSetBudgetRequiredOwnerIdRule:
    message: str

    def check(self, item: PendingRuleSetBudget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRuleSetBudgetDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingRuleSetBudget) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRuleSetBudgetValidator:
    """Runs every rule of a pending rule set budget."""

    rules: list[PendingRuleSetBudgetRule]

    def validate(self, item: PendingRuleSetBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingRuleSetBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRuleSetBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rule_set_budget_validator() -> PendingRuleSetBudgetValidator:
    return PendingRuleSetBudgetValidator(
        rules=[PendingRuleSetBudgetPriorityRangeRule(min=255, max=1000), PendingRuleSetBudgetCodeLengthRule(max_length=255), PendingRuleSetBudgetRequiredOwnerIdRule(message="pending rule set budget needs a value"), PendingRuleSetBudgetDiscountRangeRule(min=2.0, max=3823.6)],
    )


class PendingRuleSetBudgetStep(Protocol):
    """One step of the pending rule set budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRuleSetBudget, value: float) -> float: ...


@dataclass
class MinimumPendingRuleSetBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingRuleSetBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPendingRuleSetBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRuleSetBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingRuleSetBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingRuleSetBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingRuleSetBudgetEngine:
    """Runs the pending rule set budget steps in order and keeps a trace of each."""

    steps: list[PendingRuleSetBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingRuleSetBudget) -> float:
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

    def evaluate_all(self, items: list[PendingRuleSetBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_rule_set_budget_engine() -> PendingRuleSetBudgetEngine:
    return PendingRuleSetBudgetEngine(
        steps=[MinimumPendingRuleSetBudgetAdjuster(minimum=5.9), CapPendingRuleSetBudgetAdjuster(cap=24764.0), RoundingPendingRuleSetBudgetAdjuster(step=5.0)],
        trace=[],
        floor=4.9,
        ceiling=11228.4,
    )


@dataclass
class PendingRuleSetBudgetReport:
    """Totals of pending rule set budgets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_rule_set_budget_report(
    title: str,
    items: list[PendingRuleSetBudget],
    clock: Clock,
) -> PendingRuleSetBudgetReport:
    groups: dict[str, list[PendingRuleSetBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingRuleSetBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return PendingRuleSetBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_rule_set_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-rule-set-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_rule_set_budget_code(code: str) -> str:
    """Puts a pending rule set budget code in its canonical PRSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRSB-"):
        return clean
    return f"PRSB-{clean.replace(' ', '-')}"


def pending_rule_set_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_rule_set_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
