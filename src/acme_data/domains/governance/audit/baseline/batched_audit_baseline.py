"""Batched audit baselines: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedAuditBaselineStatus(StrEnum):
    """Where a batched audit baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedAuditBaseline:
    """The record of a batched audit baseline and its current status."""

    code: str
    label: str
    budget: float
    active: bool
    sequence: int
    amount: float
    phone: str
    batch_size: int
    capacity: int
    watermark: int
    bytes_scanned: int
    status: BatchedAuditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditBaselineStatus) -> bool:
        match self.status:
            case BatchedAuditBaselineStatus.PLANNED:
                return next_ == BatchedAuditBaselineStatus.COMPLETED or next_ == BatchedAuditBaselineStatus.CANCELLED
            case BatchedAuditBaselineStatus.SCHEDULED:
                return next_ == BatchedAuditBaselineStatus.CANCELLED
            case BatchedAuditBaselineStatus.IN_PROGRESS:
                match next_:
                    case BatchedAuditBaselineStatus.COMPLETED:
                        return True
                return False
            case BatchedAuditBaselineStatus.COMPLETED:
                match next_:
                    case BatchedAuditBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAuditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched audit baseline'} {self.code}"

    def effective_total(self) -> float:
        return round(self.amount - float(self.watermark), 2)

    def copy(self) -> BatchedAuditBaseline:
        return BatchedAuditBaseline(
            code=self.code,
            label=self.label,
            budget=self.budget,
            active=self.active,
            sequence=self.sequence,
            amount=self.amount,
            phone=self.phone,
            batch_size=self.batch_size,
            capacity=self.capacity,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_audit_baseline(code: str, label: str) -> BatchedAuditBaseline:
    """Starts a batched audit baseline in status planned."""
    return BatchedAuditBaseline(
        code=code,
        label=label,
        budget=0.0,
        active=False,
        sequence=0,
        amount=0.0,
        phone="",
        batch_size=0,
        capacity=0,
        watermark=0,
        bytes_scanned=0,
        status=BatchedAuditBaselineStatus.PLANNED,
    )


class BatchedAuditBaselineRule(Protocol):
    """A rule a batched audit baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditBaseline) -> list[str]: ...


@dataclass
class BatchedAuditBaselineCodeLengthRule:
    max_length: int

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditBaselinePhoneLengthRule:
    max_length: int

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedAuditBaselineCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditBaselineRequiredLabelRule:
    message: str

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditBaselineRequiredPhoneRule:
    message: str

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditBaselineBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditBaseline) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedAuditBaselineValidator:
    """Runs every rule of a batched audit baseline."""

    rules: list[BatchedAuditBaselineRule]

    def validate(self, item: BatchedAuditBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_baseline_validator() -> BatchedAuditBaselineValidator:
    return BatchedAuditBaselineValidator(
        rules=[BatchedAuditBaselineCodeLengthRule(max_length=16), BatchedAuditBaselinePhoneLengthRule(max_length=16), BatchedAuditBaselineCodePrefixRule(prefix="REF"), BatchedAuditBaselineRequiredLabelRule(message="batched audit baseline needs a value"), BatchedAuditBaselineRequiredPhoneRule(message="batched audit baseline needs this field"), BatchedAuditBaselineBudgetRangeRule(min=9.2, max=4682.9)],
    )


class BatchedAuditBaselineStep(Protocol):
    """One step of the batched audit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditBaseline, value: float) -> float: ...


@dataclass
class BatchedAuditBaselineAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: BatchedAuditBaseline, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredBatchedAuditBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedAuditBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedAuditBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAuditBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedAuditBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedAuditBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedAuditBaselineEngine:
    """Runs the batched audit baseline steps in order and keeps a trace of each."""

    steps: list[BatchedAuditBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedAuditBaseline) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAuditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_audit_baseline_engine() -> BatchedAuditBaselineEngine:
    return BatchedAuditBaselineEngine(
        steps=[BatchedAuditBaselineAmountOffsetAdjuster(weight=1.87), TieredBatchedAuditBaselineAdjuster(bounds=[1154.0, 1286.0, 4010.0, 6853.0], rates=[0.97, 1.18, 0.81, 1.1]), PercentBatchedAuditBaselineAdjuster(percent=-9.4), RoundingBatchedAuditBaselineAdjuster(step=5.0)],
        trace=[],
        floor=4.5,
        ceiling=46463.5,
    )


def batched_audit_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_audit_baseline_code(code: str) -> str:
    """Puts a batched audit baseline code in its canonical BAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAB-"):
        return clean
    return f"BAB-{clean.replace(' ', '-')}"


def batched_audit_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1522.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1522.0:
            break
        spent += amount
        accepted += 1
    return accepted
