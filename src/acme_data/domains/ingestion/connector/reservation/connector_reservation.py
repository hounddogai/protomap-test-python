"""Connector reservations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ConnectorReservationStatus(StrEnum):
    """Where a connector reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConnectorReservation:
    """A connector reservation as the connector team keeps it."""

    code: str
    title: str
    limit: int
    amount: float
    channel: str
    grace_days: int
    status: ConnectorReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConnectorReservationStatus) -> bool:
        match self.status:
            case ConnectorReservationStatus.REQUESTED:
                return next_ == ConnectorReservationStatus.REVOKED or next_ == ConnectorReservationStatus.EXPIRED
            case ConnectorReservationStatus.GRANTED:
                return next_ == ConnectorReservationStatus.REVOKED
            case ConnectorReservationStatus.REVOKED:
                match next_:
                    case ConnectorReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.amount - float(self.limit), 2)

    def copy(self) -> ConnectorReservation:
        return ConnectorReservation(
            code=self.code,
            title=self.title,
            limit=self.limit,
            amount=self.amount,
            channel=self.channel,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_connector_reservation(code: str, title: str) -> ConnectorReservation:
    """Starts a connector reservation in status requested."""
    return ConnectorReservation(
        code=code,
        title=title,
        limit=0,
        amount=0.0,
        channel="",
        grace_days=0,
        status=ConnectorReservationStatus.REQUESTED,
    )


class ConnectorReservationRule(Protocol):
    """A rule a connector reservation must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorReservation) -> list[str]: ...


@dataclass
class ConnectorReservationChannelLengthRule:
    max_length: int

    def check(self, item: ConnectorReservation) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorReservation) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ConnectorReservationTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorReservationRequiredChannelRule:
    message: str

    def check(self, item: ConnectorReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorReservation) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorReservationValidator:
    """Runs every rule of a connector reservation."""

    rules: list[ConnectorReservationRule]

    def validate(self, item: ConnectorReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_reservation_validator() -> ConnectorReservationValidator:
    return ConnectorReservationValidator(
        rules=[ConnectorReservationChannelLengthRule(max_length=1000), ConnectorReservationGraceDaysRangeRule(min=64, max=255), ConnectorReservationTitleLengthRule(max_length=255), ConnectorReservationRequiredChannelRule(message="connector reservation needs this field"), ConnectorReservationLimitRangeRule(min=32, max=3600)],
    )


class ConnectorReservationStep(Protocol):
    """One step of the connector reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorReservation, value: float) -> float: ...


@dataclass
class ChannelConnectorReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConnectorReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConnectorReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConnectorReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentConnectorReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorReservationEngine:
    """Runs the connector reservation steps in order and keeps a trace of each."""

    steps: list[ConnectorReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorReservation) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_reservation_engine() -> ConnectorReservationEngine:
    return ConnectorReservationEngine(
        steps=[ChannelConnectorReservationAdjuster(factors={"north": 1.34, "central": 1.27}), CapConnectorReservationAdjuster(cap=18655.0), MinimumConnectorReservationAdjuster(minimum=39.9), TieredConnectorReservationAdjuster(bounds=[270.0, 6030.0, 9289.0], rates=[1.08, 0.81, 1.1]), PercentConnectorReservationAdjuster(percent=-0.5), RoundingConnectorReservationAdjuster(step=0.1)],
        trace=[],
        floor=1.8,
        ceiling=73372.8,
    )


def connector_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def connector_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_connector_reservation_code(code: str) -> str:
    """Puts a connector reservation code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def connector_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
