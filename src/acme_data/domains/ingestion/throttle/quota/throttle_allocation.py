"""Throttle allocations: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.budget.sync_run_budget import classify_sync_run_budget
from acme_data.domains.ingestion.sync_run.budget.sync_run_record import SyncRunRecord
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleAllocationStatus(StrEnum):
    """Where a throttle allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleAllocation:
    """One throttle allocation, with what the planners need to act on it."""

    code: str
    title: str
    partition: str
    ratio: float
    revision: int
    watermark: int
    feature_name: str
    budget: float
    retries: int
    contact_email: str
    dataset_id: str
    status: ThrottleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleAllocationStatus) -> bool:
        match self.status:
            case ThrottleAllocationStatus.PLANNED:
                return next_ == ThrottleAllocationStatus.CANCELLED
            case ThrottleAllocationStatus.SCHEDULED:
                match next_:
                    case ThrottleAllocationStatus.IN_PROGRESS:
                        return True
                return False
            case ThrottleAllocationStatus.IN_PROGRESS:
                return next_ == ThrottleAllocationStatus.COMPLETED or next_ == ThrottleAllocationStatus.CANCELLED
            case ThrottleAllocationStatus.COMPLETED:
                return next_ == ThrottleAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: ThrottleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'throttle allocation'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.budget - self.ratio, 2)

    def copy(self) -> ThrottleAllocation:
        return ThrottleAllocation(
            code=self.code,
            title=self.title,
            partition=self.partition,
            ratio=self.ratio,
            revision=self.revision,
            watermark=self.watermark,
            feature_name=self.feature_name,
            budget=self.budget,
            retries=self.retries,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_allocation(code: str, title: str) -> ThrottleAllocation:
    """Starts a throttle allocation in status planned."""
    return ThrottleAllocation(
        code=code,
        title=title,
        partition="",
        ratio=0.0,
        revision=0,
        watermark=0,
        feature_name="",
        budget=0.0,
        retries=0,
        contact_email="",
        dataset_id="",
        status=ThrottleAllocationStatus.PLANNED,
    )


class ThrottleAllocationRule(Protocol):
    """A rule a throttle allocation must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleAllocation) -> list[str]: ...


@dataclass
class ThrottleAllocationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleAllocation) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleAllocationRequiredCodeRule:
    message: str

    def check(self, item: ThrottleAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAllocationTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleAllocationValidator:
    """Runs every rule of a throttle allocation."""

    rules: list[ThrottleAllocationRule]

    def validate(self, item: ThrottleAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_allocation_validator() -> ThrottleAllocationValidator:
    return ThrottleAllocationValidator(
        rules=[ThrottleAllocationRevisionRangeRule(min=16, max=64), ThrottleAllocationRequiredCodeRule(message="throttle allocation needs this field"), ThrottleAllocationTitleLengthRule(max_length=3600)],
    )


class ThrottleAllocationFactor(Protocol):
    """One step of the throttle allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleAllocation, value: float) -> float: ...


@dataclass
class TieredThrottleAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ThrottleAllocationBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ThrottleAllocation, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingThrottleAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedThrottleAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentThrottleAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ThrottleAllocationEngine:
    """Runs the throttle allocation steps in order and keeps a trace of each."""

    steps: list[ThrottleAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleAllocation) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_allocation_engine(flags: Registry) -> ThrottleAllocationEngine:
    return ThrottleAllocationEngine(
        steps=[TieredThrottleAllocationAdjuster(bounds=[4342.0, 4409.0, 7915.0], rates=[1.07, 1.1, 0.81]), ThrottleAllocationBudgetOffsetAdjuster(weight=1.18), RoundingThrottleAllocationAdjuster(step=5.0), FlaggedThrottleAllocationAdjuster(flags=flags, flag="throttle-allocation-manual", percent=-8.2), PercentThrottleAllocationAdjuster(percent=-15.6)],
        trace=[],
        floor=1.8,
        ceiling=7885.0,
    )


def throttle_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def throttle_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def throttle_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_throttle_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_sync_run_records_for_allocation(items: list[SyncRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_throttle_allocations_from_record(items: list[SyncRunRecord]) -> list[ThrottleAllocation]:
    out: list[ThrottleAllocation] = []
    for item in items:
        derived = new_throttle_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_throttle_allocation(item: ThrottleAllocation) -> str:
    return classify_sync_run_budget(item.adjusted_value())
