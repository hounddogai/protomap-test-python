"""Rollback reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollbackReservationStatus(StrEnum):
    """Where a rollback reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackReservation:
    """The record of a rollback reservation and its current status."""

    code: str
    name: str
    sample_rate: float
    limit: int
    created_at: int
    active: bool
    discount: float
    attempts: int
    status: RollbackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackReservationStatus) -> bool:
        match self.status:
            case RollbackReservationStatus.PROPOSED:
                match next_:
                    case RollbackReservationStatus.APPROVED | RollbackReservationStatus.WITHDRAWN:
                        return True
                return False
            case RollbackReservationStatus.APPROVED:
                return next_ == RollbackReservationStatus.WITHDRAWN
            case RollbackReservationStatus.REJECTED:
                match next_:
                    case RollbackReservationStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'rollback reservation'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.sample_rate - float(self.attempts), 2)

    def copy(self) -> RollbackReservation:
        return RollbackReservation(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            limit=self.limit,
            created_at=self.created_at,
            active=self.active,
            discount=self.discount,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rollback_reservation(code: str, name: str) -> RollbackReservation:
    """Starts a rollback reservation in status proposed."""
    return RollbackReservation(
        code=code,
        name=name,
        sample_rate=0.0,
        limit=0,
        created_at=0,
        active=False,
        discount=0.0,
        attempts=0,
        status=RollbackReservationStatus.PROPOSED,
    )


class RollbackReservationRule(Protocol):
    """A rule a rollback reservation must pass. Check returns its problems, or none."""

    def check(self, item: RollbackReservation) -> list[str]: ...


@dataclass
class RollbackReservationCodePrefixRule:
    prefix: str

    def check(self, item: RollbackReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackReservationLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollbackReservation) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackReservationRequiredCodeRule:
    message: str

    def check(self, item: RollbackReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackReservationRequiredNameRule:
    message: str

    def check(self, item: RollbackReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackReservationCodeLengthRule:
    max_length: int

    def check(self, item: RollbackReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackReservationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollbackReservation) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RollbackReservationValidator:
    """Runs every rule of a rollback reservation."""

    rules: list[RollbackReservationRule]

    def validate(self, item: RollbackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_reservation_validator() -> RollbackReservationValidator:
    return RollbackReservationValidator(
        rules=[RollbackReservationCodePrefixRule(prefix="OPS"), RollbackReservationLimitRangeRule(min=1000, max=1000), RollbackReservationRequiredCodeRule(message="rollback reservation needs this field"), RollbackReservationRequiredNameRule(message="rollback reservation needs this field"), RollbackReservationCodeLengthRule(max_length=32), RollbackReservationSampleRateRangeRule(min=7.8, max=1065.7)],
    )


class RollbackReservationStep(Protocol):
    """One step of the rollback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackReservation, value: float) -> float: ...


@dataclass
class CapRollbackReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRollbackReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollbackReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollbackReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollbackReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollbackReservationEngine:
    """Runs the rollback reservation steps in order and keeps a trace of each."""

    steps: list[RollbackReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackReservation) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_reservation_engine() -> RollbackReservationEngine:
    return RollbackReservationEngine(
        steps=[CapRollbackReservationAdjuster(cap=11424.0), NameRollbackReservationAdjuster(factors={"south": 0.79}), TieredRollbackReservationAdjuster(bounds=[509.0, 1195.0, 8233.0], rates=[1.17, 1.08, 1.06]), MinimumRollbackReservationAdjuster(minimum=12.9)],
        trace=[],
        floor=3.4,
        ceiling=32445.3,
    )


@dataclass
class RollbackReservationView:
    """How screens and exports show a rollback reservation."""

    code_text: str
    name: str
    sample_rate: str
    limit: str
    created_at: str
    active: str
    discount_text: str
    attempts: str
    status_label: str


def to_rollback_reservation_view(item: RollbackReservation) -> RollbackReservationView:
    return RollbackReservationView(
        code_text=item.code,
        name=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        limit=str(item.limit),
        created_at=str(item.created_at),
        active=f"{item.active}",
        discount_text=format(item.discount, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_reservation_views(items: list[RollbackReservation]) -> list[RollbackReservationView]:
    views: list[RollbackReservationView] = []
    for item in items:
        views.append(to_rollback_reservation_view(item))
    return views


def sum_rollback_reservation_view(view: RollbackReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_limit = int(view.limit)
    parsed_created_at = int(view.created_at)
    return parsed_sample_rate + float(parsed_limit) + float(parsed_created_at)


def rollback_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_rollback_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rollback_reservation(score: float) -> str:
    """Names the band a rollback reservation score falls in."""
    if score < 14.7:
        return "watch"
    if score < 32.4:
        return "critical"
    if score < 76.2:
        return "low"
    return "medium"


def rollback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81616.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81616.0:
            break
        spent += amount
        accepted += 1
    return accepted
