"""Seasonal exposure reservations: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExposureReservationStatus(StrEnum):
    """Where a seasonal exposure reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalExposureReservation:
    """A seasonal exposure reservation. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    quantity: int
    retries: int
    column: str
    phone: str
    rate: float
    name: str
    accuracy: float
    ratio: float
    status: SeasonalExposureReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureReservationStatus) -> bool:
        match self.status:
            case SeasonalExposureReservationStatus.PLANNED:
                return next_ == SeasonalExposureReservationStatus.COMPLETED
            case SeasonalExposureReservationStatus.SCHEDULED:
                match next_:
                    case SeasonalExposureReservationStatus.COMPLETED:
                        return True
                return False
            case SeasonalExposureReservationStatus.IN_PROGRESS:
                return next_ == SeasonalExposureReservationStatus.COMPLETED
            case SeasonalExposureReservationStatus.COMPLETED:
                return next_ == SeasonalExposureReservationStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalExposureReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.rate - self.ratio, 2)

    def copy(self) -> SeasonalExposureReservation:
        return SeasonalExposureReservation(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            quantity=self.quantity,
            retries=self.retries,
            column=self.column,
            phone=self.phone,
            rate=self.rate,
            name=self.name,
            accuracy=self.accuracy,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_exposure_reservation(code: str, title: str) -> SeasonalExposureReservation:
    """Starts a seasonal exposure reservation in status planned."""
    return SeasonalExposureReservation(
        code=code,
        title=title,
        sequence=0,
        quantity=0,
        retries=0,
        column="",
        phone="",
        rate=0.0,
        name="",
        accuracy=0.0,
        ratio=0.0,
        status=SeasonalExposureReservationStatus.PLANNED,
    )


class SeasonalExposureReservationRule(Protocol):
    """A rule a seasonal exposure reservation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExposureReservation) -> list[str]: ...


@dataclass
class SeasonalExposureReservationPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureReservation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureReservationCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureReservationQuantityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExposureReservation) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExposureReservationRequiredTitleRule:
    message: str

    def check(self, item: SeasonalExposureReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalExposureReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class SeasonalExposureReservationValidator:
    """Runs every rule of a seasonal exposure reservation."""

    rules: list[SeasonalExposureReservationRule]

    def validate(self, item: SeasonalExposureReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExposureReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExposureReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_exposure_reservation_validator() -> SeasonalExposureReservationValidator:
    return SeasonalExposureReservationValidator(
        rules=[SeasonalExposureReservationPhoneLengthRule(max_length=1000), SeasonalExposureReservationCodeLengthRule(max_length=16), SeasonalExposureReservationQuantityRangeRule(min=120, max=255), SeasonalExposureReservationRequiredTitleRule(message="seasonal exposure reservation needs a value"), SeasonalExposureReservationAllowedCodeRule(allowed=["fallback", "global"])],
    )


class SeasonalExposureReservationFactor(Protocol):
    """One step of the seasonal exposure reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float: ...


@dataclass
class FlaggedSeasonalExposureReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalExposureReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalExposureReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSeasonalExposureReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalExposureReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExposureReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExposureReservationEngine:
    """Runs the seasonal exposure reservation steps in order and keeps a trace of each."""

    steps: list[SeasonalExposureReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalExposureReservation) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[SeasonalExposureReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_exposure_reservation_engine(flags: Registry) -> SeasonalExposureReservationEngine:
    return SeasonalExposureReservationEngine(
        steps=[FlaggedSeasonalExposureReservationAdjuster(flags=flags, flag="seasonal-exposure-reservation-pending", percent=-7.5), MinimumSeasonalExposureReservationAdjuster(minimum=17.8), RoundingSeasonalExposureReservationAdjuster(step=0.05), TieredSeasonalExposureReservationAdjuster(bounds=[604.0, 5621.0], rates=[0.91, 0.82]), PercentSeasonalExposureReservationAdjuster(percent=21.8)],
        trace=[],
        floor=5.0,
        ceiling=8223.2,
    )


@dataclass
class SeasonalExposureReservationReport:
    """Totals of seasonal exposure reservations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_seasonal_exposure_reservation_report(
    title: str,
    items: list[SeasonalExposureReservation],
    clock: Clock,
) -> SeasonalExposureReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExposureReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_exposure_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_exposure_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_seasonal_exposure_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-exposure-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
