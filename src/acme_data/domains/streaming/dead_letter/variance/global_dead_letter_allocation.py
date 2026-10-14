"""Global dead letter allocations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalDeadLetterAllocationStatus(StrEnum):
    """Where a global dead letter allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalDeadLetterAllocation:
    """One global dead letter allocation, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    minimum: float
    sample_rate: float
    score: float
    status: GlobalDeadLetterAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterAllocationStatus) -> bool:
        match self.status:
            case GlobalDeadLetterAllocationStatus.PROPOSED:
                match next_:
                    case GlobalDeadLetterAllocationStatus.APPROVED:
                        return True
                return False
            case GlobalDeadLetterAllocationStatus.APPROVED:
                return next_ == GlobalDeadLetterAllocationStatus.WITHDRAWN
            case GlobalDeadLetterAllocationStatus.REJECTED:
                match next_:
                    case GlobalDeadLetterAllocationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(self.sample_rate * self.minimum, 2)

    def copy(self) -> GlobalDeadLetterAllocation:
        return GlobalDeadLetterAllocation(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            minimum=self.minimum,
            sample_rate=self.sample_rate,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_dead_letter_allocation(code: str, title: str) -> GlobalDeadLetterAllocation:
    """Starts a global dead letter allocation in status proposed."""
    return GlobalDeadLetterAllocation(
        code=code,
        title=title,
        ends_at=0,
        minimum=0.0,
        sample_rate=0.0,
        score=0.0,
        status=GlobalDeadLetterAllocationStatus.PROPOSED,
    )


class GlobalDeadLetterAllocationRule(Protocol):
    """A rule a global dead letter allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterAllocation) -> list[str]: ...


@dataclass
class GlobalDeadLetterAllocationCodePrefixRule:
    prefix: str

    def check(self, item: GlobalDeadLetterAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalDeadLetterAllocationRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeadLetterAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterAllocationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalDeadLetterAllocation) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class GlobalDeadLetterAllocationValidator:
    """Runs every rule of a global dead letter allocation."""

    rules: list[GlobalDeadLetterAllocationRule]

    def validate(self, item: GlobalDeadLetterAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeadLetterAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_allocation_validator() -> GlobalDeadLetterAllocationValidator:
    return GlobalDeadLetterAllocationValidator(
        rules=[GlobalDeadLetterAllocationCodePrefixRule(prefix="REF"), GlobalDeadLetterAllocationRequiredCodeRule(message="global dead letter allocation needs a value"), GlobalDeadLetterAllocationSampleRateRangeRule(min=4.3, max=2620.1)],
    )


class GlobalDeadLetterAllocationAdjuster(Protocol):
    """One step of the global dead letter allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float: ...


@dataclass
class GlobalDeadLetterAllocationEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredGlobalDeadLetterAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalDeadLetterAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalDeadLetterAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlobalDeadLetterAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalDeadLetterAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalDeadLetterAllocationEngine:
    """Runs the global dead letter allocation steps in order and keeps a trace of each."""

    steps: list[GlobalDeadLetterAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalDeadLetterAllocation) -> float:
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

    def evaluate_all(self, items: list[GlobalDeadLetterAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_dead_letter_allocation_engine() -> GlobalDeadLetterAllocationEngine:
    return GlobalDeadLetterAllocationEngine(
        steps=[GlobalDeadLetterAllocationEndsAtOffsetAdjuster(weight=1.07), TieredGlobalDeadLetterAllocationAdjuster(bounds=[4572.0, 7013.0, 7353.0], rates=[0.89, 1.14, 1.13]), CapGlobalDeadLetterAllocationAdjuster(cap=8825.0), MinimumGlobalDeadLetterAllocationAdjuster(minimum=3.7), RoundingGlobalDeadLetterAllocationAdjuster(step=5.0)],
        trace=[],
        floor=4.7,
        ceiling=54218.1,
    )


def classify_global_dead_letter_allocation(score: float) -> str:
    """Names the band a global dead letter allocation score falls in."""
    if score < 26.2:
        return "medium"
    if score < 59.3:
        return "minimal"
    if score < 83.4:
        return "low"
    return "watch"


def merge_global_dead_letter_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_dead_letter_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def global_dead_letter_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47591.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47591.0:
            break
        spent += amount
        accepted += 1
    return accepted
