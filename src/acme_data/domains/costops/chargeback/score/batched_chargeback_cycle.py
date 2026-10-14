"""Batched chargeback cycles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedChargebackCycleStatus(StrEnum):
    """Where a batched chargeback cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedChargebackCycle:
    """One batched chargeback cycle, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    segment: str
    region: str
    column: str
    quantity: int
    accuracy: float
    category: str
    status: BatchedChargebackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedChargebackCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedChargebackCycleStatus) -> bool:
        match self.status:
            case BatchedChargebackCycleStatus.IDLE:
                match next_:
                    case BatchedChargebackCycleStatus.READY | BatchedChargebackCycleStatus.STOPPED:
                        return True
                return False
            case BatchedChargebackCycleStatus.WARMING:
                match next_:
                    case BatchedChargebackCycleStatus.READY | BatchedChargebackCycleStatus.DRAINING:
                        return True
                return False
            case BatchedChargebackCycleStatus.READY:
                match next_:
                    case BatchedChargebackCycleStatus.DRAINING | BatchedChargebackCycleStatus.STOPPED:
                        return True
                return False
            case BatchedChargebackCycleStatus.DRAINING:
                return next_ == BatchedChargebackCycleStatus.STOPPED
        return False

    def move_to(self, next_: BatchedChargebackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched chargeback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.score - float(self.quantity), 2)

    def copy(self) -> BatchedChargebackCycle:
        return BatchedChargebackCycle(
            code=self.code,
            label=self.label,
            score=self.score,
            segment=self.segment,
            region=self.region,
            column=self.column,
            quantity=self.quantity,
            accuracy=self.accuracy,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_chargeback_cycle(code: str, label: str) -> BatchedChargebackCycle:
    """Starts a batched chargeback cycle in status idle."""
    return BatchedChargebackCycle(
        code=code,
        label=label,
        score=0.0,
        segment="",
        region="",
        column="",
        quantity=0,
        accuracy=0.0,
        category="",
        status=BatchedChargebackCycleStatus.IDLE,
    )


class BatchedChargebackCycleRule(Protocol):
    """A rule a batched chargeback cycle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedChargebackCycle) -> list[str]: ...


@dataclass
class BatchedChargebackCycleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedChargebackCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class BatchedChargebackCycleSegmentLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackCycle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackCycleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackCycleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedChargebackCycle) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedChargebackCycleRequiredRegionRule:
    message: str

    def check(self, item: BatchedChargebackCycle) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedChargebackCycleValidator:
    """Runs every rule of a batched chargeback cycle."""

    rules: list[BatchedChargebackCycleRule]

    def validate(self, item: BatchedChargebackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedChargebackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedChargebackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_chargeback_cycle_validator() -> BatchedChargebackCycleValidator:
    return BatchedChargebackCycleValidator(
        rules=[BatchedChargebackCycleAllowedLabelRule(allowed=[]), BatchedChargebackCycleSegmentLengthRule(max_length=32), BatchedChargebackCycleLabelLengthRule(max_length=255), BatchedChargebackCycleQuantityRangeRule(min=32, max=64), BatchedChargebackCycleRequiredRegionRule(message="batched chargeback cycle needs this field")],
    )


class BatchedChargebackCycleFactor(Protocol):
    """One step of the batched chargeback cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float: ...


@dataclass
class FlaggedBatchedChargebackCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedChargebackCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedChargebackCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentBatchedChargebackCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumBatchedChargebackCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedChargebackCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedChargebackCycleEngine:
    """Runs the batched chargeback cycle steps in order and keeps a trace of each."""

    steps: list[BatchedChargebackCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedChargebackCycle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedChargebackCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_chargeback_cycle_engine(flags: Registry) -> BatchedChargebackCycleEngine:
    return BatchedChargebackCycleEngine(
        steps=[FlaggedBatchedChargebackCycleAdjuster(flags=flags, flag="batched-chargeback-cycle-tiered", percent=6.5), PercentBatchedChargebackCycleAdjuster(percent=10.2), RoundingBatchedChargebackCycleAdjuster(step=0.05), SegmentBatchedChargebackCycleAdjuster(factors={"central": 0.78, "south": 1.39, "online": 1.31}), MinimumBatchedChargebackCycleAdjuster(minimum=9.9)],
        trace=[],
        floor=1.7,
        ceiling=37202.5,
    )


@dataclass
class BatchedChargebackCycleReport:
    """Totals of batched chargeback cycles by segment."""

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


def build_batched_chargeback_cycle_report(
    title: str,
    items: list[BatchedChargebackCycle],
    clock: Clock,
) -> BatchedChargebackCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedChargebackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_chargeback_cycle(score: float) -> str:
    """Names the band a batched chargeback cycle score falls in."""
    if score < 7.2:
        return "ok"
    if score < 66.9:
        return "low"
    if score < 67.5:
        return "high"
    if score < 99.0:
        return "medium"
    return "critical"


def batched_chargeback_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16616.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16616.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_chargeback_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_chargeback_cycle_code(code: str) -> str:
    """Puts a batched chargeback cycle code in its canonical BCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCC-"):
        return clean
    return f"BCC-{clean.replace(' ', '-')}"
