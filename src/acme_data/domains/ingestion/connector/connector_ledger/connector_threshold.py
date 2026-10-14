"""Connector thresholds: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ConnectorThresholdStatus(StrEnum):
    """Where a connector threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorThreshold:
    """One connector threshold, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    discount: float
    timezone: str
    job_id: str
    status: ConnectorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorThresholdStatus) -> bool:
        match self.status:
            case ConnectorThresholdStatus.REQUESTED:
                return next_ == ConnectorThresholdStatus.GRANTED or next_ == ConnectorThresholdStatus.REVOKED
            case ConnectorThresholdStatus.GRANTED:
                return next_ == ConnectorThresholdStatus.REVOKED
            case ConnectorThresholdStatus.REVOKED:
                return next_ == ConnectorThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: ConnectorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'connector threshold'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ConnectorThreshold:
        return ConnectorThreshold(
            code=self.code,
            name=self.name,
            phone=self.phone,
            discount=self.discount,
            timezone=self.timezone,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_threshold(code: str, name: str) -> ConnectorThreshold:
    """Starts a connector threshold in status requested."""
    return ConnectorThreshold(
        code=code,
        name=name,
        phone="",
        discount=0.0,
        timezone="",
        job_id="",
        status=ConnectorThresholdStatus.REQUESTED,
    )


class ConnectorThresholdRule(Protocol):
    """A rule a connector threshold must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorThreshold) -> list[str]: ...


@dataclass
class ConnectorThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConnectorThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ConnectorThresholdRequiredPhoneRule:
    message: str

    def check(self, item: ConnectorThreshold) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorThresholdPhoneLengthRule:
    max_length: int

    def check(self, item: ConnectorThreshold) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorThresholdValidator:
    """Runs every rule of a connector threshold."""

    rules: list[ConnectorThresholdRule]

    def validate(self, item: ConnectorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_threshold_validator() -> ConnectorThresholdValidator:
    return ConnectorThresholdValidator(
        rules=[ConnectorThresholdAllowedCodeRule(allowed=["pending"]), ConnectorThresholdRequiredPhoneRule(message="connector threshold needs this field"), ConnectorThresholdPhoneLengthRule(max_length=3600)],
    )


class ConnectorThresholdAdjuster(Protocol):
    """One step of the connector threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorThreshold, value: float) -> float: ...


@dataclass
class TieredConnectorThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConnectorThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameConnectorThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConnectorThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConnectorThresholdEngine:
    """Runs the connector threshold steps in order and keeps a trace of each."""

    steps: list[ConnectorThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_threshold_engine() -> ConnectorThresholdEngine:
    return ConnectorThresholdEngine(
        steps=[TieredConnectorThresholdAdjuster(bounds=[6622.0, 7471.0], rates=[1.11, 1.03]), RoundingConnectorThresholdAdjuster(step=5.0), NameConnectorThresholdAdjuster(factors={"west": 1.26, "online": 1.12, "retail": 1.23})],
        trace=[],
        floor=3.5,
        ceiling=44117.3,
    )


def connector_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_connector_threshold(score: float) -> str:
    """Names the band a connector threshold score falls in."""
    if score < 28.3:
        return "ok"
    if score < 68.1:
        return "low"
    return "critical"
