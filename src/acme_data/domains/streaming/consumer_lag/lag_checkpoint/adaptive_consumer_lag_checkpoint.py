"""Adaptive consumer lag checkpoints: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveConsumerLagCheckpointStatus(StrEnum):
    """Where a adaptive consumer lag checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveConsumerLagCheckpoint:
    """A adaptive consumer lag checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    partition: str
    phone: str
    quantity: int
    status: AdaptiveConsumerLagCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsumerLagCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsumerLagCheckpointStatus) -> bool:
        match self.status:
            case AdaptiveConsumerLagCheckpointStatus.REQUESTED:
                return next_ == AdaptiveConsumerLagCheckpointStatus.GRANTED
            case AdaptiveConsumerLagCheckpointStatus.GRANTED:
                return next_ == AdaptiveConsumerLagCheckpointStatus.REVOKED or next_ == AdaptiveConsumerLagCheckpointStatus.EXPIRED
            case AdaptiveConsumerLagCheckpointStatus.REVOKED:
                match next_:
                    case AdaptiveConsumerLagCheckpointStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConsumerLagCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consumer lag checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveConsumerLagCheckpoint:
        return AdaptiveConsumerLagCheckpoint(
            code=self.code,
            title=self.title,
            column=self.column,
            partition=self.partition,
            phone=self.phone,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_consumer_lag_checkpoint(code: str, title: str) -> AdaptiveConsumerLagCheckpoint:
    """Starts a adaptive consumer lag checkpoint in status requested."""
    return AdaptiveConsumerLagCheckpoint(
        code=code,
        title=title,
        column="",
        partition="",
        phone="",
        quantity=0,
        status=AdaptiveConsumerLagCheckpointStatus.REQUESTED,
    )


class AdaptiveConsumerLagCheckpointRule(Protocol):
    """A rule a adaptive consumer lag checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]: ...


@dataclass
class AdaptiveConsumerLagCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsumerLagCheckpointAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is stale"]
        return []


@dataclass
class AdaptiveConsumerLagCheckpointRequiredPartitionRule:
    message: str

    def check(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsumerLagCheckpointColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConsumerLagCheckpointValidator:
    """Runs every rule of a adaptive consumer lag checkpoint."""

    rules: list[AdaptiveConsumerLagCheckpointRule]

    def validate(self, item: AdaptiveConsumerLagCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveConsumerLagCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsumerLagCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consumer_lag_checkpoint_validator() -> AdaptiveConsumerLagCheckpointValidator:
    return AdaptiveConsumerLagCheckpointValidator(
        rules=[AdaptiveConsumerLagCheckpointPartitionLengthRule(max_length=1000), AdaptiveConsumerLagCheckpointAllowedPartitionRule(allowed=["lenient"]), AdaptiveConsumerLagCheckpointRequiredPartitionRule(message="adaptive consumer lag checkpoint needs this field"), AdaptiveConsumerLagCheckpointColumnLengthRule(max_length=120)],
    )


class AdaptiveConsumerLagCheckpointAdjuster(Protocol):
    """One step of the adaptive consumer lag checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsumerLagCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveConsumerLagCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveConsumerLagCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveConsumerLagCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConsumerLagCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveConsumerLagCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveConsumerLagCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveConsumerLagCheckpointQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: AdaptiveConsumerLagCheckpoint, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class AdaptiveConsumerLagCheckpointEngine:
    """Runs the adaptive consumer lag checkpoint steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsumerLagCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveConsumerLagCheckpoint) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveConsumerLagCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_consumer_lag_checkpoint_engine(flags: Registry) -> AdaptiveConsumerLagCheckpointEngine:
    return AdaptiveConsumerLagCheckpointEngine(
        steps=[FlaggedAdaptiveConsumerLagCheckpointAdjuster(flags=flags, flag="adaptive-consumer-lag-checkpoint-manual", percent=-9.7), PercentAdaptiveConsumerLagCheckpointAdjuster(percent=13.0), TieredAdaptiveConsumerLagCheckpointAdjuster(bounds=[1725.0, 7876.0], rates=[1.1, 0.84]), AdaptiveConsumerLagCheckpointQuantityOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=0.8,
        ceiling=95597.1,
    )


def adaptive_consumer_lag_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def adaptive_consumer_lag_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_consumer_lag_checkpoint_code(code: str) -> str:
    """Puts a adaptive consumer lag checkpoint code in its canonical ACLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACLC-"):
        return clean
    return f"ACLC-{clean.replace(' ', '-')}"


def classify_adaptive_consumer_lag_checkpoint(score: float) -> str:
    """Names the band a adaptive consumer lag checkpoint score falls in."""
    if score < 22.3:
        return "high"
    if score < 29.5:
        return "critical"
    if score < 32.0:
        return "ok"
    if score < 68.8:
        return "elevated"
    return "low"
