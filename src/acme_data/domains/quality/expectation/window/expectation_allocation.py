"""Expectation allocations: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_checkpoint.check_run_proposal import CheckRunProposal
from acme_data.domains.quality.check_run.run_checkpoint.seasonal_check_run_batch import (
    normalize_seasonal_check_run_batch_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExpectationAllocationStatus(StrEnum):
    """Where a expectation allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExpectationAllocation:
    """The record of a expectation allocation and its current status."""

    code: str
    name: str
    starts_at: int
    category: str
    duration_minutes: int
    expires_at: int
    timezone: str
    drift: float
    country: str
    job_id: str
    updated_at: int
    status: ExpectationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExpectationAllocationStatus) -> bool:
        match self.status:
            case ExpectationAllocationStatus.PROPOSED:
                match next_:
                    case ExpectationAllocationStatus.REJECTED:
                        return True
                return False
            case ExpectationAllocationStatus.APPROVED:
                return next_ == ExpectationAllocationStatus.WITHDRAWN
            case ExpectationAllocationStatus.REJECTED:
                match next_:
                    case ExpectationAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) - self.drift, 2)

    def copy(self) -> ExpectationAllocation:
        return ExpectationAllocation(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            category=self.category,
            duration_minutes=self.duration_minutes,
            expires_at=self.expires_at,
            timezone=self.timezone,
            drift=self.drift,
            country=self.country,
            job_id=self.job_id,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_expectation_allocation(code: str, name: str) -> ExpectationAllocation:
    """Starts a expectation allocation in status proposed."""
    return ExpectationAllocation(
        code=code,
        name=name,
        starts_at=0,
        category="",
        duration_minutes=0,
        expires_at=0,
        timezone="",
        drift=0.0,
        country="",
        job_id="",
        updated_at=0,
        status=ExpectationAllocationStatus.PROPOSED,
    )


class ExpectationAllocationRule(Protocol):
    """A rule a expectation allocation must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationAllocation) -> list[str]: ...


@dataclass
class ExpectationAllocationRequiredTimezoneRule:
    message: str

    def check(self, item: ExpectationAllocation) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationAllocation) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ExpectationAllocationExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationAllocation) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationAllocationValidator:
    """Runs every rule of a expectation allocation."""

    rules: list[ExpectationAllocationRule]

    def validate(self, item: ExpectationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_allocation_validator() -> ExpectationAllocationValidator:
    return ExpectationAllocationValidator(
        rules=[ExpectationAllocationRequiredTimezoneRule(message="expectation allocation needs a value"), ExpectationAllocationStartsAtRangeRule(min=255, max=86400), ExpectationAllocationExpiresAtRangeRule(min=64, max=1000)],
    )


class ExpectationAllocationAdjuster(Protocol):
    """One step of the expectation allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationAllocation, value: float) -> float: ...


@dataclass
class PercentExpectationAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExpectationAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExpectationAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationAllocationExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ExpectationAllocation, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CategoryExpectationAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ExpectationAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExpectationAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationAllocationEngine:
    """Runs the expectation allocation steps in order and keeps a trace of each."""

    steps: list[ExpectationAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationAllocation) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_allocation_engine(flags: Registry) -> ExpectationAllocationEngine:
    return ExpectationAllocationEngine(
        steps=[PercentExpectationAllocationAdjuster(percent=15.5), RoundingExpectationAllocationAdjuster(step=1.0), ExpectationAllocationExpiresAtOffsetAdjuster(weight=1.19), CategoryExpectationAllocationAdjuster(factors={"east": 1.17, "north": 1.3}), FlaggedExpectationAllocationAdjuster(flags=flags, flag="expectation-allocation-legacy", percent=3.3)],
        trace=[],
        floor=2.0,
        ceiling=78822.8,
    )


@dataclass
class ExpectationAllocationView:
    """How screens and exports show a expectation allocation."""

    code: str
    name: str
    starts_at_text: str
    category: str
    duration_minutes_text: str
    expires_at_text: str
    timezone: str
    drift: str
    country: str
    job_id: str
    updated_at: str
    status_label: str


def to_expectation_allocation_view(item: ExpectationAllocation) -> ExpectationAllocationView:
    return ExpectationAllocationView(
        code=item.code,
        name=item.name,
        starts_at_text=str(item.starts_at),
        category=item.category,
        duration_minutes_text=str(item.duration_minutes),
        expires_at_text=str(item.expires_at),
        timezone=item.timezone,
        drift=format(item.drift, ".2f"),
        country=item.country,
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_allocation_views(items: list[ExpectationAllocation]) -> list[ExpectationAllocationView]:
    views: list[ExpectationAllocationView] = []
    for item in items:
        views.append(to_expectation_allocation_view(item))
    return views


def sum_expectation_allocation_view(view: ExpectationAllocationView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_starts_at) + float(parsed_duration_minutes) + float(parsed_expires_at)


def expectation_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_expectation_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74031.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74031.0:
            break
        spent += amount
        accepted += 1
    return accepted


def expectation_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_check_run_proposals_for_allocation(items: list[CheckRunProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_expectation_allocations_from_proposal(items: list[CheckRunProposal]) -> list[ExpectationAllocation]:
    out: list[ExpectationAllocation] = []
    for item in items:
        derived = new_expectation_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_expectation_allocation(item: ExpectationAllocation) -> str:
    return normalize_seasonal_check_run_batch_code(item.code)
