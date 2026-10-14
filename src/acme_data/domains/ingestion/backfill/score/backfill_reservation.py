"""Backfill reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BackfillReservationStatus(StrEnum):
    """Where a backfill reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillReservation:
    """A backfill reservation. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    expires_at: int
    checksum: str
    version: int
    unit: str
    status: BackfillReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillReservationStatus) -> bool:
        match self.status:
            case BackfillReservationStatus.CREATED:
                return next_ == BackfillReservationStatus.PUBLISHED or next_ == BackfillReservationStatus.RETIRED
            case BackfillReservationStatus.VALIDATED:
                match next_:
                    case BackfillReservationStatus.PUBLISHED | BackfillReservationStatus.RETIRED:
                        return True
                return False
            case BackfillReservationStatus.PUBLISHED:
                return next_ == BackfillReservationStatus.RETIRED
        return False

    def move_to(self, next_: BackfillReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.version) - float(self.expires_at), 2)

    def copy(self) -> BackfillReservation:
        return BackfillReservation(
            code=self.code,
            name=self.name,
            active=self.active,
            expires_at=self.expires_at,
            checksum=self.checksum,
            version=self.version,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_backfill_reservation(code: str, name: str) -> BackfillReservation:
    """Starts a backfill reservation in status created."""
    return BackfillReservation(
        code=code,
        name=name,
        active=False,
        expires_at=0,
        checksum="",
        version=0,
        unit="",
        status=BackfillReservationStatus.CREATED,
    )


class BackfillReservationRule(Protocol):
    """A rule a backfill reservation must pass. Check returns its problems, or none."""

    def check(self, item: BackfillReservation) -> list[str]: ...


@dataclass
class BackfillReservationUnitLengthRule:
    max_length: int

    def check(self, item: BackfillReservation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillReservationRequiredChecksumRule:
    message: str

    def check(self, item: BackfillReservation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillReservationCodeLengthRule:
    max_length: int

    def check(self, item: BackfillReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillReservationChecksumLengthRule:
    max_length: int

    def check(self, item: BackfillReservation) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillReservationValidator:
    """Runs every rule of a backfill reservation."""

    rules: list[BackfillReservationRule]

    def validate(self, item: BackfillReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_reservation_validator() -> BackfillReservationValidator:
    return BackfillReservationValidator(
        rules=[BackfillReservationUnitLengthRule(max_length=32), BackfillReservationRequiredChecksumRule(message="backfill reservation needs this field"), BackfillReservationCodeLengthRule(max_length=86400), BackfillReservationChecksumLengthRule(max_length=80)],
    )


class BackfillReservationFactor(Protocol):
    """One step of the backfill reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillReservation, value: float) -> float: ...


@dataclass
class TieredBackfillReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBackfillReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBackfillReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitBackfillReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BackfillReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BackfillReservationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: BackfillReservation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class BackfillReservationEngine:
    """Runs the backfill reservation steps in order and keeps a trace of each."""

    steps: list[BackfillReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillReservation) -> float:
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

    def evaluate_all(self, items: list[BackfillReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_reservation_engine(flags: Registry) -> BackfillReservationEngine:
    return BackfillReservationEngine(
        steps=[TieredBackfillReservationAdjuster(bounds=[4660.0, 5276.0, 8863.0], rates=[1.18, 1.12, 0.9]), FlaggedBackfillReservationAdjuster(flags=flags, flag="backfill-reservation-strict", percent=-4.3), PercentBackfillReservationAdjuster(percent=-22.9), UnitBackfillReservationAdjuster(factors={"retail": 0.95}), BackfillReservationVersionOffsetAdjuster(weight=0.06)],
        trace=[],
        floor=2.4,
        ceiling=82625.6,
    )


@dataclass
class BackfillReservationView:
    """How screens and exports show a backfill reservation."""

    code: str
    name: str
    active: str
    expires_at: str
    checksum_text: str
    version: str
    unit: str
    status_label: str


def to_backfill_reservation_view(item: BackfillReservation) -> BackfillReservationView:
    return BackfillReservationView(
        code=truncate(item.code, 40),
        name=item.name,
        active=f"{item.active}",
        expires_at=str(item.expires_at),
        checksum_text=item.checksum,
        version=str(item.version),
        unit=truncate(item.unit, 40),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_reservation_views(items: list[BackfillReservation]) -> list[BackfillReservationView]:
    views: list[BackfillReservationView] = []
    for item in items:
        views.append(to_backfill_reservation_view(item))
    return views


def sum_backfill_reservation_view(view: BackfillReservationView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version)
    return float(parsed_expires_at) + float(parsed_version)


def backfill_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def backfill_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
