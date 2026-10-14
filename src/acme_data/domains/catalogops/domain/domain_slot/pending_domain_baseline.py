"""Pending domain baselines: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingDomainBaselineStatus(StrEnum):
    """Where a pending domain baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingDomainBaseline:
    """A pending domain baseline as the domain team keeps it."""

    code: str
    label: str
    discount: float
    attempts: int
    maximum: float
    partition: str
    rate: float
    budget: float
    version: int
    segment: str
    priority: int
    status: PendingDomainBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainBaselineStatus) -> bool:
        match self.status:
            case PendingDomainBaselineStatus.NEW:
                match next_:
                    case PendingDomainBaselineStatus.DONE | PendingDomainBaselineStatus.FAILED:
                        return True
                return False
            case PendingDomainBaselineStatus.QUEUED:
                return next_ == PendingDomainBaselineStatus.RUNNING or next_ == PendingDomainBaselineStatus.FAILED
            case PendingDomainBaselineStatus.RUNNING:
                return next_ == PendingDomainBaselineStatus.DONE or next_ == PendingDomainBaselineStatus.FAILED
            case PendingDomainBaselineStatus.DONE:
                match next_:
                    case PendingDomainBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDomainBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'pending domain baseline'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.version) + float(self.priority), 2)

    def copy(self) -> PendingDomainBaseline:
        return PendingDomainBaseline(
            code=self.code,
            label=self.label,
            discount=self.discount,
            attempts=self.attempts,
            maximum=self.maximum,
            partition=self.partition,
            rate=self.rate,
            budget=self.budget,
            version=self.version,
            segment=self.segment,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_domain_baseline(code: str, label: str) -> PendingDomainBaseline:
    """Starts a pending domain baseline in status new."""
    return PendingDomainBaseline(
        code=code,
        label=label,
        discount=0.0,
        attempts=0,
        maximum=0.0,
        partition="",
        rate=0.0,
        budget=0.0,
        version=0,
        segment="",
        priority=0,
        status=PendingDomainBaselineStatus.NEW,
    )


class PendingDomainBaselineRule(Protocol):
    """A rule a pending domain baseline must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainBaseline) -> list[str]: ...


@dataclass
class PendingDomainBaselineRequiredSegmentRule:
    message: str

    def check(self, item: PendingDomainBaseline) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainBaselineDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingDomainBaseline) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PendingDomainBaselineLabelLengthRule:
    max_length: int

    def check(self, item: PendingDomainBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainBaselineMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PendingDomainBaseline) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PendingDomainBaselineSegmentLengthRule:
    max_length: int

    def check(self, item: PendingDomainBaseline) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainBaselineRequiredLabelRule:
    message: str

    def check(self, item: PendingDomainBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainBaselineValidator:
    """Runs every rule of a pending domain baseline."""

    rules: list[PendingDomainBaselineRule]

    def validate(self, item: PendingDomainBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDomainBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_baseline_validator() -> PendingDomainBaselineValidator:
    return PendingDomainBaselineValidator(
        rules=[PendingDomainBaselineRequiredSegmentRule(message="pending domain baseline needs this field"), PendingDomainBaselineDiscountRangeRule(min=6.7, max=444.6), PendingDomainBaselineLabelLengthRule(max_length=120), PendingDomainBaselineMaximumRangeRule(min=5.6, max=2462.8), PendingDomainBaselineSegmentLengthRule(max_length=120), PendingDomainBaselineRequiredLabelRule(message="pending domain baseline needs an entry")],
    )


class PendingDomainBaselineModifier(Protocol):
    """One step of the pending domain baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDomainBaseline, value: float) -> float: ...


@dataclass
class MinimumPendingDomainBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDomainBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingDomainBaselineMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PendingDomainBaseline, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class SegmentPendingDomainBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PendingDomainBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingDomainBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDomainBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingDomainBaselineEngine:
    """Runs the pending domain baseline steps in order and keeps a trace of each."""

    steps: list[PendingDomainBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingDomainBaseline) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[PendingDomainBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_domain_baseline_engine() -> PendingDomainBaselineEngine:
    return PendingDomainBaselineEngine(
        steps=[MinimumPendingDomainBaselineAdjuster(minimum=1.9), PendingDomainBaselineMaximumOffsetAdjuster(weight=1.29), SegmentPendingDomainBaselineAdjuster(factors={"east": 0.81, "retail": 1.06}), RoundingPendingDomainBaselineAdjuster(step=0.25)],
        trace=[],
        floor=0.5,
        ceiling=39691.0,
    )


def pending_domain_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def pending_domain_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_domain_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
