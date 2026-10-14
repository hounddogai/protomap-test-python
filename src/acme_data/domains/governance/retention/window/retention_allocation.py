"""Retention allocations: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.baseline.purpose_baseline import purpose_baseline_weight
from acme_data.domains.governance.purpose.baseline.regional_purpose_profile import RegionalPurposeProfile
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionAllocationStatus(StrEnum):
    """Where a retention allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionAllocation:
    """The record of a retention allocation and its current status."""

    code: str
    name: str
    approved: bool
    notes: str
    sequence: int
    budget: float
    retries: int
    label: str
    status: RetentionAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionAllocationStatus) -> bool:
        match self.status:
            case RetentionAllocationStatus.PROPOSED:
                return next_ == RetentionAllocationStatus.REJECTED
            case RetentionAllocationStatus.APPROVED:
                return next_ == RetentionAllocationStatus.REJECTED or next_ == RetentionAllocationStatus.WITHDRAWN
            case RetentionAllocationStatus.REJECTED:
                return next_ == RetentionAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: RetentionAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) * float(self.sequence), 2)

    def copy(self) -> RetentionAllocation:
        return RetentionAllocation(
            code=self.code,
            name=self.name,
            approved=self.approved,
            notes=self.notes,
            sequence=self.sequence,
            budget=self.budget,
            retries=self.retries,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_allocation(code: str, name: str) -> RetentionAllocation:
    """Starts a retention allocation in status proposed."""
    return RetentionAllocation(
        code=code,
        name=name,
        approved=False,
        notes="",
        sequence=0,
        budget=0.0,
        retries=0,
        label="",
        status=RetentionAllocationStatus.PROPOSED,
    )


class RetentionAllocationRule(Protocol):
    """A rule a retention allocation must pass. Check returns its problems, or none."""

    def check(self, item: RetentionAllocation) -> list[str]: ...


@dataclass
class RetentionAllocationCodeLengthRule:
    max_length: int

    def check(self, item: RetentionAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionAllocationRequiredNameRule:
    message: str

    def check(self, item: RetentionAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionAllocationBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RetentionAllocation) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionAllocationRequiredLabelRule:
    message: str

    def check(self, item: RetentionAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionAllocationNameLengthRule:
    max_length: int

    def check(self, item: RetentionAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionAllocationApprovedGuardRule:
    limit: int

    def check(self, item: RetentionAllocation) -> list[str]:
        if item.approved and item.sequence > self.limit:
            return [f"sequence {item.sequence} exceeds {self.limit} while approved"]
        return []


@dataclass
class RetentionAllocationValidator:
    """Runs every rule of a retention allocation."""

    rules: list[RetentionAllocationRule]

    def validate(self, item: RetentionAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_allocation_validator() -> RetentionAllocationValidator:
    return RetentionAllocationValidator(
        rules=[RetentionAllocationCodeLengthRule(max_length=16), RetentionAllocationRequiredNameRule(message="retention allocation needs a value"), RetentionAllocationBudgetRangeRule(min=8.4, max=4006.1), RetentionAllocationRequiredLabelRule(message="retention allocation needs an entry"), RetentionAllocationNameLengthRule(max_length=32), RetentionAllocationApprovedGuardRule(limit=3600)],
    )


class RetentionAllocationFactor(Protocol):
    """One step of the retention allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionAllocation, value: float) -> float: ...


@dataclass
class TieredRetentionAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionAllocationBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: RetentionAllocation, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapRetentionAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RetentionAllocationEngine:
    """Runs the retention allocation steps in order and keeps a trace of each."""

    steps: list[RetentionAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionAllocation) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RetentionAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_allocation_engine() -> RetentionAllocationEngine:
    return RetentionAllocationEngine(
        steps=[TieredRetentionAllocationAdjuster(bounds=[400.0, 2878.0], rates=[0.99, 1.1]), RetentionAllocationBudgetOffsetAdjuster(weight=1.25), CapRetentionAllocationAdjuster(cap=36333.0)],
        trace=[],
        floor=0.8,
        ceiling=41837.7,
    )


@dataclass
class RetentionAllocationView:
    """How screens and exports show a retention allocation."""

    code: str
    name_text: str
    approved: str
    notes: str
    sequence_text: str
    budget_text: str
    retries: str
    label: str
    status_label: str


def to_retention_allocation_view(item: RetentionAllocation) -> RetentionAllocationView:
    return RetentionAllocationView(
        code=item.code,
        name_text=item.name,
        approved=f"{item.approved}",
        notes=item.notes,
        sequence_text=str(item.sequence),
        budget_text=format(item.budget, ".2f"),
        retries=str(item.retries),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_retention_allocation_views(items: list[RetentionAllocation]) -> list[RetentionAllocationView]:
    views: list[RetentionAllocationView] = []
    for item in items:
        views.append(to_retention_allocation_view(item))
    return views


def sum_retention_allocation_view(view: RetentionAllocationView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_budget = float(view.budget_text)
    parsed_retries = int(view.retries)
    return float(parsed_sequence) + parsed_budget + float(parsed_retries)


def retention_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62824.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62824.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_retention_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_regional_purpose_profiles_for_allocation(items: list[RegionalPurposeProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_retention_allocations_from_profile(items: list[RegionalPurposeProfile]) -> list[RetentionAllocation]:
    out: list[RetentionAllocation] = []
    for item in items:
        derived = new_retention_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_retention_allocation(item: RetentionAllocation) -> float:
    return purpose_baseline_weight(5, True)
