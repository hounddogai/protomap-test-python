"""Strict dead letter reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictDeadLetterReservationStatus(StrEnum):
    """Where a strict dead letter reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictDeadLetterReservation:
    """A strict dead letter reservation. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    summary: str
    contact_email: str
    segment: str
    minimum: float
    partition: str
    grace_days: int
    status: StrictDeadLetterReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeadLetterReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictDeadLetterReservationStatus) -> bool:
        match self.status:
            case StrictDeadLetterReservationStatus.REQUESTED:
                match next_:
                    case StrictDeadLetterReservationStatus.GRANTED | StrictDeadLetterReservationStatus.REVOKED:
                        return True
                return False
            case StrictDeadLetterReservationStatus.GRANTED:
                return next_ == StrictDeadLetterReservationStatus.REVOKED
            case StrictDeadLetterReservationStatus.REVOKED:
                return next_ == StrictDeadLetterReservationStatus.EXPIRED
        return False

    def move_to(self, next_: StrictDeadLetterReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict dead letter reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict dead letter reservation'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.attempts), 2)

    def copy(self) -> StrictDeadLetterReservation:
        return StrictDeadLetterReservation(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            summary=self.summary,
            contact_email=self.contact_email,
            segment=self.segment,
            minimum=self.minimum,
            partition=self.partition,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_dead_letter_reservation(code: str, name: str) -> StrictDeadLetterReservation:
    """Starts a strict dead letter reservation in status requested."""
    return StrictDeadLetterReservation(
        code=code,
        name=name,
        attempts=0,
        summary="",
        contact_email="",
        segment="",
        minimum=0.0,
        partition="",
        grace_days=0,
        status=StrictDeadLetterReservationStatus.REQUESTED,
    )


class StrictDeadLetterReservationRule(Protocol):
    """A rule a strict dead letter reservation must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeadLetterReservation) -> list[str]: ...


@dataclass
class StrictDeadLetterReservationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: StrictDeadLetterReservation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDeadLetterReservationContactEmailLengthRule:
    max_length: int

    def check(self, item: StrictDeadLetterReservation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeadLetterReservationRequiredNameRule:
    message: str

    def check(self, item: StrictDeadLetterReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeadLetterReservationCodeLengthRule:
    max_length: int

    def check(self, item: StrictDeadLetterReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeadLetterReservationRequiredContactEmailRule:
    message: str

    def check(self, item: StrictDeadLetterReservation) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeadLetterReservationValidator:
    """Runs every rule of a strict dead letter reservation."""

    rules: list[StrictDeadLetterReservationRule]

    def validate(self, item: StrictDeadLetterReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDeadLetterReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeadLetterReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_dead_letter_reservation_validator() -> StrictDeadLetterReservationValidator:
    return StrictDeadLetterReservationValidator(
        rules=[StrictDeadLetterReservationMinimumRangeRule(min=5.4, max=1183.0), StrictDeadLetterReservationContactEmailLengthRule(max_length=3600), StrictDeadLetterReservationRequiredNameRule(message="strict dead letter reservation needs a value"), StrictDeadLetterReservationCodeLengthRule(max_length=64), StrictDeadLetterReservationRequiredContactEmailRule(message="strict dead letter reservation needs a value")],
    )


class StrictDeadLetterReservationModifier(Protocol):
    """One step of the strict dead letter reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDeadLetterReservation, value: float) -> float: ...


@dataclass
class SegmentStrictDeadLetterReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictDeadLetterReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictDeadLetterReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictDeadLetterReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStrictDeadLetterReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictDeadLetterReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictDeadLetterReservationEngine:
    """Runs the strict dead letter reservation steps in order and keeps a trace of each."""

    steps: list[StrictDeadLetterReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictDeadLetterReservation) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictDeadLetterReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_dead_letter_reservation_engine() -> StrictDeadLetterReservationEngine:
    return StrictDeadLetterReservationEngine(
        steps=[SegmentStrictDeadLetterReservationAdjuster(factors={"east": 0.91, "central": 1.05, "retail": 0.89}), RoundingStrictDeadLetterReservationAdjuster(step=0.25), MinimumStrictDeadLetterReservationAdjuster(minimum=49.3)],
        trace=[],
        floor=3.6,
        ceiling=34912.1,
    )


@dataclass
class StrictDeadLetterReservationView:
    """How screens and exports show a strict dead letter reservation."""

    code_text: str
    name: str
    attempts: str
    summary: str
    contact_email: str
    segment: str
    minimum: str
    partition_text: str
    grace_days_text: str
    status_label: str


def to_strict_dead_letter_reservation_view(item: StrictDeadLetterReservation) -> StrictDeadLetterReservationView:
    return StrictDeadLetterReservationView(
        code_text=item.code,
        name=item.name,
        attempts=str(item.attempts),
        summary=item.summary,
        contact_email=truncate(item.contact_email, 120),
        segment=item.segment,
        minimum=format(item.minimum, ".2f"),
        partition_text=item.partition,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_strict_dead_letter_reservation_views(
    items: list[StrictDeadLetterReservation],
) -> list[StrictDeadLetterReservationView]:
    views: list[StrictDeadLetterReservationView] = []
    for item in items:
        views.append(to_strict_dead_letter_reservation_view(item))
    return views


def sum_strict_dead_letter_reservation_view(view: StrictDeadLetterReservationView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_minimum = float(view.minimum)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_attempts) + parsed_minimum + float(parsed_grace_days)


def classify_strict_dead_letter_reservation(score: float) -> str:
    """Names the band a strict dead letter reservation score falls in."""
    if score < 46.8:
        return "ok"
    if score < 59.7:
        return "medium"
    if score < 84.4:
        return "low"
    return "watch"


def strict_dead_letter_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85472.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85472.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_dead_letter_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_strict_dead_letter_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-dead-letter-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
