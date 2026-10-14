"""Measure reservations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureReservationStatus(StrEnum):
    """Where a measure reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureReservation:
    """A measure reservation. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    timezone: str
    archived: bool
    retries: int
    ends_at: int
    grace_days: int
    bytes_scanned: int
    null_ratio: float
    ratio: float
    status: MeasureReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureReservationStatus) -> bool:
        match self.status:
            case MeasureReservationStatus.IDLE:
                return next_ == MeasureReservationStatus.DRAINING or next_ == MeasureReservationStatus.STOPPED
            case MeasureReservationStatus.WARMING:
                match next_:
                    case MeasureReservationStatus.READY | MeasureReservationStatus.DRAINING:
                        return True
                return False
            case MeasureReservationStatus.READY:
                return next_ == MeasureReservationStatus.DRAINING or next_ == MeasureReservationStatus.STOPPED
            case MeasureReservationStatus.DRAINING:
                return next_ == MeasureReservationStatus.STOPPED
        return False

    def move_to(self, next_: MeasureReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'measure reservation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) + float(self.revision), 2)

    def copy(self) -> MeasureReservation:
        return MeasureReservation(
            code=self.code,
            label=self.label,
            revision=self.revision,
            timezone=self.timezone,
            archived=self.archived,
            retries=self.retries,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_reservation(code: str, label: str) -> MeasureReservation:
    """Starts a measure reservation in status idle."""
    return MeasureReservation(
        code=code,
        label=label,
        revision=0,
        timezone="",
        archived=False,
        retries=0,
        ends_at=0,
        grace_days=0,
        bytes_scanned=0,
        null_ratio=0.0,
        ratio=0.0,
        status=MeasureReservationStatus.IDLE,
    )


class MeasureReservationRule(Protocol):
    """A rule a measure reservation must pass. Check returns its problems, or none."""

    def check(self, item: MeasureReservation) -> list[str]: ...


@dataclass
class MeasureReservationGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: MeasureReservation) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureReservationRequiredLabelRule:
    message: str

    def check(self, item: MeasureReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureReservationRevisionRangeRule:
    min: int
    max: int

    def check(self, item: MeasureReservation) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureReservationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: MeasureReservation) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureReservationTimezoneLengthRule:
    max_length: int

    def check(self, item: MeasureReservation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureReservationValidator:
    """Runs every rule of a measure reservation."""

    rules: list[MeasureReservationRule]

    def validate(self, item: MeasureReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_reservation_validator() -> MeasureReservationValidator:
    return MeasureReservationValidator(
        rules=[MeasureReservationGraceDaysRangeRule(min=64, max=64), MeasureReservationRequiredLabelRule(message="measure reservation needs a value"), MeasureReservationRevisionRangeRule(min=16, max=86400), MeasureReservationRetriesRangeRule(min=64, max=86400), MeasureReservationTimezoneLengthRule(max_length=120)],
    )


class MeasureReservationStep(Protocol):
    """One step of the measure reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureReservation, value: float) -> float: ...


@dataclass
class FlaggedMeasureReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentMeasureReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMeasureReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapMeasureReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureReservationEngine:
    """Runs the measure reservation steps in order and keeps a trace of each."""

    steps: list[MeasureReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MeasureReservation) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[MeasureReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_measure_reservation_engine(flags: Registry) -> MeasureReservationEngine:
    return MeasureReservationEngine(
        steps=[FlaggedMeasureReservationAdjuster(flags=flags, flag="measure-reservation-tiered", percent=2.3), RoundingMeasureReservationAdjuster(step=0.1), PercentMeasureReservationAdjuster(percent=11.4), MinimumMeasureReservationAdjuster(minimum=41.7), CapMeasureReservationAdjuster(cap=36525.0)],
        trace=[],
        floor=4.5,
        ceiling=90033.5,
    )


@dataclass
class MeasureReservationReport:
    """Totals of measure reservations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_measure_reservation_report(
    title: str,
    items: list[MeasureReservation],
    clock: Clock,
) -> MeasureReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MeasureReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def measure_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def measure_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
