"""Connector windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorWindowStatus(StrEnum):
    """Where a connector window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConnectorWindow:
    """A connector window. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    limit: int
    drift: float
    floor_value: float
    watermark: int
    starts_at: int
    ratio: float
    ceiling: float
    feature_name: str
    status: ConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConnectorWindowStatus) -> bool:
        match self.status:
            case ConnectorWindowStatus.IDLE:
                return next_ == ConnectorWindowStatus.STOPPED
            case ConnectorWindowStatus.WARMING:
                match next_:
                    case ConnectorWindowStatus.DRAINING | ConnectorWindowStatus.STOPPED:
                        return True
                return False
            case ConnectorWindowStatus.READY:
                match next_:
                    case ConnectorWindowStatus.DRAINING | ConnectorWindowStatus.STOPPED:
                        return True
                return False
            case ConnectorWindowStatus.DRAINING:
                match next_:
                    case ConnectorWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.floor_value - self.ratio, 2)

    def copy(self) -> ConnectorWindow:
        return ConnectorWindow(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            limit=self.limit,
            drift=self.drift,
            floor_value=self.floor_value,
            watermark=self.watermark,
            starts_at=self.starts_at,
            ratio=self.ratio,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_window(code: str, name: str) -> ConnectorWindow:
    """Starts a connector window in status idle."""
    return ConnectorWindow(
        code=code,
        name=name,
        null_ratio=0.0,
        limit=0,
        drift=0.0,
        floor_value=0.0,
        watermark=0,
        starts_at=0,
        ratio=0.0,
        ceiling=0.0,
        feature_name="",
        status=ConnectorWindowStatus.IDLE,
    )


class ConnectorWindowRule(Protocol):
    """A rule a connector window must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorWindow) -> list[str]: ...


@dataclass
class ConnectorWindowRequiredFeatureNameRule:
    message: str

    def check(self, item: ConnectorWindow) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorWindowNameLengthRule:
    max_length: int

    def check(self, item: ConnectorWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorWindowRequiredNameRule:
    message: str

    def check(self, item: ConnectorWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorWindowNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorWindow) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConnectorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ConnectorWindowValidator:
    """Runs every rule of a connector window."""

    rules: list[ConnectorWindowRule]

    def validate(self, item: ConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_window_validator() -> ConnectorWindowValidator:
    return ConnectorWindowValidator(
        rules=[ConnectorWindowRequiredFeatureNameRule(message="connector window needs an entry"), ConnectorWindowNameLengthRule(max_length=3600), ConnectorWindowRequiredNameRule(message="connector window needs a value"), ConnectorWindowNullRatioRangeRule(min=9.0, max=4982.0), ConnectorWindowAllowedNameRule(allowed=[])],
    )


class ConnectorWindowFactor(Protocol):
    """One step of the connector window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorWindow, value: float) -> float: ...


@dataclass
class NameConnectorWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConnectorWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConnectorWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConnectorWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorWindowEngine:
    """Runs the connector window steps in order and keeps a trace of each."""

    steps: list[ConnectorWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorWindow) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ConnectorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_window_engine() -> ConnectorWindowEngine:
    return ConnectorWindowEngine(
        steps=[NameConnectorWindowAdjuster(factors={"online": 0.73, "south": 0.86, "west": 1.35}), TieredConnectorWindowAdjuster(bounds=[3452.0, 7149.0, 7818.0], rates=[0.94, 1.16, 1.07]), RoundingConnectorWindowAdjuster(step=0.5)],
        trace=[],
        floor=3.5,
        ceiling=5672.9,
    )


def connector_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37433.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37433.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_connector_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
