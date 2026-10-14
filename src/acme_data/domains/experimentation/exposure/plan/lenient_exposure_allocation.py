"""Lenient exposure allocations: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.variant_schedule.lenient_variant_rule import (
    lenient_variant_rule_bucket,
)
from acme_data.domains.experimentation.variant.variant_schedule.strict_variant_schedule import StrictVariantSchedule
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LenientExposureAllocationStatus(StrEnum):
    """Where a lenient exposure allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientExposureAllocation:
    """A lenient exposure allocation. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    floor_value: float
    channel: str
    approved: bool
    tags: list[str]
    ends_at: int
    status: LenientExposureAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExposureAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientExposureAllocationStatus) -> bool:
        match self.status:
            case LenientExposureAllocationStatus.IDLE:
                match next_:
                    case LenientExposureAllocationStatus.WARMING | LenientExposureAllocationStatus.READY:
                        return True
                return False
            case LenientExposureAllocationStatus.WARMING:
                return next_ == LenientExposureAllocationStatus.READY
            case LenientExposureAllocationStatus.READY:
                return next_ == LenientExposureAllocationStatus.DRAINING or next_ == LenientExposureAllocationStatus.STOPPED
            case LenientExposureAllocationStatus.DRAINING:
                return next_ == LenientExposureAllocationStatus.STOPPED
        return False

    def move_to(self, next_: LenientExposureAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient exposure allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.ends_at) * self.floor_value, 2)

    def copy(self) -> LenientExposureAllocation:
        return LenientExposureAllocation(
            code=self.code,
            label=self.label,
            phone=self.phone,
            floor_value=self.floor_value,
            channel=self.channel,
            approved=self.approved,
            tags=self.tags,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_exposure_allocation(code: str, label: str) -> LenientExposureAllocation:
    """Starts a lenient exposure allocation in status idle."""
    return LenientExposureAllocation(
        code=code,
        label=label,
        phone="",
        floor_value=0.0,
        channel="",
        approved=False,
        tags=[],
        ends_at=0,
        status=LenientExposureAllocationStatus.IDLE,
    )


class LenientExposureAllocationRule(Protocol):
    """A rule a lenient exposure allocation must pass. Check returns its problems, or none."""

    def check(self, item: LenientExposureAllocation) -> list[str]: ...


@dataclass
class LenientExposureAllocationRequiredChannelRule:
    message: str

    def check(self, item: LenientExposureAllocation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientExposureAllocationLabelLengthRule:
    max_length: int

    def check(self, item: LenientExposureAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExposureAllocationPhoneLengthRule:
    max_length: int

    def check(self, item: LenientExposureAllocation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientExposureAllocationValidator:
    """Runs every rule of a lenient exposure allocation."""

    rules: list[LenientExposureAllocationRule]

    def validate(self, item: LenientExposureAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientExposureAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientExposureAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_exposure_allocation_validator() -> LenientExposureAllocationValidator:
    return LenientExposureAllocationValidator(
        rules=[LenientExposureAllocationRequiredChannelRule(message="lenient exposure allocation needs an entry"), LenientExposureAllocationLabelLengthRule(max_length=80), LenientExposureAllocationPhoneLengthRule(max_length=1000)],
    )


class LenientExposureAllocationFactor(Protocol):
    """One step of the lenient exposure allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExposureAllocation, value: float) -> float: ...


@dataclass
class TieredLenientExposureAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExposureAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientExposureAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientExposureAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientExposureAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientExposureAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExposureAllocationEngine:
    """Runs the lenient exposure allocation steps in order and keeps a trace of each."""

    steps: list[LenientExposureAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientExposureAllocation) -> float:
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

    def evaluate_all(self, items: list[LenientExposureAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_exposure_allocation_engine(flags: Registry) -> LenientExposureAllocationEngine:
    return LenientExposureAllocationEngine(
        steps=[TieredLenientExposureAllocationAdjuster(bounds=[3437.0, 7670.0, 9015.0, 9874.0], rates=[0.84, 0.93, 1.03, 1.05]), MinimumLenientExposureAllocationAdjuster(minimum=37.9), FlaggedLenientExposureAllocationAdjuster(flags=flags, flag="lenient-exposure-allocation-strict", percent=8.8)],
        trace=[],
        floor=0.7,
        ceiling=63557.8,
    )


def merge_lenient_exposure_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_exposure_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5429.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5429.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_exposure_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_strict_variant_schedules_for_allocation(items: list[StrictVariantSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_lenient_exposure_allocations_from_schedule(
    items: list[StrictVariantSchedule],
) -> list[LenientExposureAllocation]:
    out: list[LenientExposureAllocation] = []
    for item in items:
        derived = new_lenient_exposure_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_lenient_exposure_allocation(item: LenientExposureAllocation) -> str:
    return lenient_variant_rule_bucket(item.net_total())
