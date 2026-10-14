"""Manual chargeback cycles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualChargebackCycleStatus(StrEnum):
    """Where a manual chargeback cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualChargebackCycle:
    """A manual chargeback cycle as the chargeback team keeps it."""

    code: str
    title: str
    reviewer: str
    bytes_scanned: int
    active: bool
    sequence: int
    status: ManualChargebackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackCycleStatus) -> bool:
        match self.status:
            case ManualChargebackCycleStatus.IDLE:
                return next_ == ManualChargebackCycleStatus.WARMING or next_ == ManualChargebackCycleStatus.DRAINING
            case ManualChargebackCycleStatus.WARMING:
                return next_ == ManualChargebackCycleStatus.DRAINING or next_ == ManualChargebackCycleStatus.STOPPED
            case ManualChargebackCycleStatus.READY:
                return next_ == ManualChargebackCycleStatus.DRAINING or next_ == ManualChargebackCycleStatus.STOPPED
            case ManualChargebackCycleStatus.DRAINING:
                return next_ == ManualChargebackCycleStatus.STOPPED
        return False

    def move_to(self, next_: ManualChargebackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.sequence) + float(self.bytes_scanned), 2)

    def copy(self) -> ManualChargebackCycle:
        return ManualChargebackCycle(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_chargeback_cycle(code: str, title: str) -> ManualChargebackCycle:
    """Starts a manual chargeback cycle in status idle."""
    return ManualChargebackCycle(
        code=code,
        title=title,
        reviewer="",
        bytes_scanned=0,
        active=False,
        sequence=0,
        status=ManualChargebackCycleStatus.IDLE,
    )


class ManualChargebackCycleRule(Protocol):
    """A rule a manual chargeback cycle must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackCycle) -> list[str]: ...


@dataclass
class ManualChargebackCycleRequiredReviewerRule:
    message: str

    def check(self, item: ManualChargebackCycle) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackCycleCodePrefixRule:
    prefix: str

    def check(self, item: ManualChargebackCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualChargebackCycleCodeLengthRule:
    max_length: int

    def check(self, item: ManualChargebackCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackCycleValidator:
    """Runs every rule of a manual chargeback cycle."""

    rules: list[ManualChargebackCycleRule]

    def validate(self, item: ManualChargebackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualChargebackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_cycle_validator() -> ManualChargebackCycleValidator:
    return ManualChargebackCycleValidator(
        rules=[ManualChargebackCycleRequiredReviewerRule(message="manual chargeback cycle needs an entry"), ManualChargebackCycleCodePrefixRule(prefix="Q"), ManualChargebackCycleCodeLengthRule(max_length=80)],
    )


class ManualChargebackCycleModifier(Protocol):
    """One step of the manual chargeback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackCycle, value: float) -> float: ...


@dataclass
class PercentManualChargebackCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualChargebackCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualChargebackCycleSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ManualChargebackCycle, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingManualChargebackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualChargebackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualChargebackCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualChargebackCycleEngine:
    """Runs the manual chargeback cycle steps in order and keeps a trace of each."""

    steps: list[ManualChargebackCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualChargebackCycle) -> float:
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

    def evaluate_all(self, items: list[ManualChargebackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_chargeback_cycle_engine() -> ManualChargebackCycleEngine:
    return ManualChargebackCycleEngine(
        steps=[PercentManualChargebackCycleAdjuster(percent=6.1), ManualChargebackCycleSequenceOffsetAdjuster(weight=0.04), RoundingManualChargebackCycleAdjuster(step=0.05), TieredManualChargebackCycleAdjuster(bounds=[3431.0, 3808.0, 4761.0, 9859.0], rates=[1.08, 1.08, 0.92, 1.06])],
        trace=[],
        floor=4.8,
        ceiling=17674.6,
    )


def manual_chargeback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50805.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50805.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_chargeback_cycle(score: float) -> str:
    """Names the band a manual chargeback cycle score falls in."""
    if score < 12.6:
        return "watch"
    if score < 40.6:
        return "minimal"
    if score < 50.5:
        return "ok"
    if score < 87.2:
        return "low"
    return "medium"


def merge_manual_chargeback_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
