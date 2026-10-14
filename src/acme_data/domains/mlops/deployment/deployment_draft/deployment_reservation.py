"""Deployment reservations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentReservationStatus(StrEnum):
    """Where a deployment reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentReservation:
    """The record of a deployment reservation and its current status."""

    code: str
    name: str
    capacity: int
    ends_at: int
    column: str
    status: DeploymentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentReservationStatus) -> bool:
        match self.status:
            case DeploymentReservationStatus.NEW:
                match next_:
                    case DeploymentReservationStatus.DONE:
                        return True
                return False
            case DeploymentReservationStatus.QUEUED:
                match next_:
                    case DeploymentReservationStatus.FAILED:
                        return True
                return False
            case DeploymentReservationStatus.RUNNING:
                match next_:
                    case DeploymentReservationStatus.FAILED:
                        return True
                return False
            case DeploymentReservationStatus.DONE:
                match next_:
                    case DeploymentReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.capacity) - float(self.ends_at), 2)

    def copy(self) -> DeploymentReservation:
        return DeploymentReservation(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            ends_at=self.ends_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_reservation(code: str, name: str) -> DeploymentReservation:
    """Starts a deployment reservation in status new."""
    return DeploymentReservation(
        code=code,
        name=name,
        capacity=0,
        ends_at=0,
        column="",
        status=DeploymentReservationStatus.NEW,
    )


class DeploymentReservationRule(Protocol):
    """A rule a deployment reservation must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentReservation) -> list[str]: ...


@dataclass
class DeploymentReservationColumnLengthRule:
    max_length: int

    def check(self, item: DeploymentReservation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentReservationCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentReservationNameLengthRule:
    max_length: int

    def check(self, item: DeploymentReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentReservationRequiredNameRule:
    message: str

    def check(self, item: DeploymentReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentReservationCapacityRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentReservation) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class DeploymentReservationValidator:
    """Runs every rule of a deployment reservation."""

    rules: list[DeploymentReservationRule]

    def validate(self, item: DeploymentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_reservation_validator() -> DeploymentReservationValidator:
    return DeploymentReservationValidator(
        rules=[DeploymentReservationColumnLengthRule(max_length=1000), DeploymentReservationCodePrefixRule(prefix="X"), DeploymentReservationNameLengthRule(max_length=16), DeploymentReservationRequiredNameRule(message="deployment reservation needs a value"), DeploymentReservationCapacityRangeRule(min=80, max=1000)],
    )


class DeploymentReservationFactor(Protocol):
    """One step of the deployment reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentReservation, value: float) -> float: ...


@dataclass
class NameDeploymentReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeploymentReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentReservationEngine:
    """Runs the deployment reservation steps in order and keeps a trace of each."""

    steps: list[DeploymentReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentReservation) -> float:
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

    def evaluate_all(self, items: list[DeploymentReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_reservation_engine() -> DeploymentReservationEngine:
    return DeploymentReservationEngine(
        steps=[NameDeploymentReservationAdjuster(factors={"east": 1.11}), TieredDeploymentReservationAdjuster(bounds=[1534.0, 5047.0, 6871.0], rates=[0.88, 0.9, 0.85]), CapDeploymentReservationAdjuster(cap=34991.0)],
        trace=[],
        floor=4.8,
        ceiling=71832.1,
    )


def deployment_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_deployment_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
