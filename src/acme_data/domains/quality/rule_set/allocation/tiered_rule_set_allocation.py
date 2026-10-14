"""Tiered rule set allocations: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.group.quarantine_group import QuarantineGroup
from acme_data.domains.quality.quarantine.group.quarantine_override import normalize_quarantine_override_code
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredRuleSetAllocationStatus(StrEnum):
    """Where a tiered rule set allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredRuleSetAllocation:
    """A tiered rule set allocation as the rule set team keeps it."""

    code: str
    label: str
    ceiling: float
    amount: float
    unit: str
    reviewer: str
    starts_at: int
    attempts: int
    window_days: int
    approved: bool
    description: str
    status: TieredRuleSetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetAllocationStatus) -> bool:
        match self.status:
            case TieredRuleSetAllocationStatus.CREATED:
                return next_ == TieredRuleSetAllocationStatus.PUBLISHED
            case TieredRuleSetAllocationStatus.VALIDATED:
                return next_ == TieredRuleSetAllocationStatus.PUBLISHED or next_ == TieredRuleSetAllocationStatus.RETIRED
            case TieredRuleSetAllocationStatus.PUBLISHED:
                match next_:
                    case TieredRuleSetAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRuleSetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.amount + float(self.starts_at), 2)

    def copy(self) -> TieredRuleSetAllocation:
        return TieredRuleSetAllocation(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            amount=self.amount,
            unit=self.unit,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            attempts=self.attempts,
            window_days=self.window_days,
            approved=self.approved,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_rule_set_allocation(code: str, label: str) -> TieredRuleSetAllocation:
    """Starts a tiered rule set allocation in status created."""
    return TieredRuleSetAllocation(
        code=code,
        label=label,
        ceiling=0.0,
        amount=0.0,
        unit="",
        reviewer="",
        starts_at=0,
        attempts=0,
        window_days=0,
        approved=False,
        description="",
        status=TieredRuleSetAllocationStatus.CREATED,
    )


class TieredRuleSetAllocationRule(Protocol):
    """A rule a tiered rule set allocation must pass. Check returns its problems, or none."""

    def check(self, item: TieredRuleSetAllocation) -> list[str]: ...


@dataclass
class TieredRuleSetAllocationRequiredLabelRule:
    message: str

    def check(self, item: TieredRuleSetAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetAllocationCodePrefixRule:
    prefix: str

    def check(self, item: TieredRuleSetAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredRuleSetAllocationRequiredCodeRule:
    message: str

    def check(self, item: TieredRuleSetAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetAllocationValidator:
    """Runs every rule of a tiered rule set allocation."""

    rules: list[TieredRuleSetAllocationRule]

    def validate(self, item: TieredRuleSetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredRuleSetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRuleSetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rule_set_allocation_validator() -> TieredRuleSetAllocationValidator:
    return TieredRuleSetAllocationValidator(
        rules=[TieredRuleSetAllocationRequiredLabelRule(message="tiered rule set allocation needs an entry"), TieredRuleSetAllocationCodePrefixRule(prefix="REF"), TieredRuleSetAllocationRequiredCodeRule(message="tiered rule set allocation needs this field")],
    )


class TieredRuleSetAllocationAdjuster(Protocol):
    """One step of the tiered rule set allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRuleSetAllocation, value: float) -> float: ...


@dataclass
class RoundingTieredRuleSetAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRuleSetAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitTieredRuleSetAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredRuleSetAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredRuleSetAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredRuleSetAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredRuleSetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRuleSetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRuleSetAllocationEngine:
    """Runs the tiered rule set allocation steps in order and keeps a trace of each."""

    steps: list[TieredRuleSetAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredRuleSetAllocation) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[TieredRuleSetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_rule_set_allocation_engine() -> TieredRuleSetAllocationEngine:
    return TieredRuleSetAllocationEngine(
        steps=[RoundingTieredRuleSetAllocationAdjuster(step=5.0), UnitTieredRuleSetAllocationAdjuster(factors={"north": 1.27, "west": 1.37, "central": 0.89}), MinimumTieredRuleSetAllocationAdjuster(minimum=10.7), CapTieredRuleSetAllocationAdjuster(cap=18467.0)],
        trace=[],
        floor=4.0,
        ceiling=52340.0,
    )


@dataclass
class TieredRuleSetAllocationView:
    """How screens and exports show a tiered rule set allocation."""

    code: str
    label_text: str
    ceiling: str
    amount_text: str
    unit: str
    reviewer: str
    starts_at: str
    attempts: str
    window_days: str
    approved_text: str
    description_text: str
    status_label: str


def to_tiered_rule_set_allocation_view(item: TieredRuleSetAllocation) -> TieredRuleSetAllocationView:
    return TieredRuleSetAllocationView(
        code=item.code,
        label_text=item.label,
        ceiling=format(item.ceiling, ".2f"),
        amount_text=format(item.amount, ".2f"),
        unit=item.unit,
        reviewer=truncate(item.reviewer, 120),
        starts_at=str(item.starts_at),
        attempts=str(item.attempts),
        window_days=str(item.window_days),
        approved_text=f"{item.approved}",
        description_text=truncate(item.description, 64),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rule_set_allocation_views(items: list[TieredRuleSetAllocation]) -> list[TieredRuleSetAllocationView]:
    views: list[TieredRuleSetAllocationView] = []
    for item in items:
        views.append(to_tiered_rule_set_allocation_view(item))
    return views


def sum_tiered_rule_set_allocation_view(view: TieredRuleSetAllocationView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_amount = float(view.amount_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_ceiling + parsed_amount + float(parsed_starts_at)


def tiered_rule_set_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def tiered_rule_set_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1164.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1164.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_quarantine_groups_for_allocation(items: list[QuarantineGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_tiered_rule_set_allocations_from_group(items: list[QuarantineGroup]) -> list[TieredRuleSetAllocation]:
    out: list[TieredRuleSetAllocation] = []
    for item in items:
        derived = new_tiered_rule_set_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_tiered_rule_set_allocation(item: TieredRuleSetAllocation) -> str:
    return normalize_quarantine_override_code(item.code)
