"""Adaptive exposure reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class AdaptiveExposureReservationStatus(StrEnum):
    """Where a adaptive exposure reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveExposureReservation:
    """One adaptive exposure reservation, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    attempts: int
    currency: str
    checksum: str
    cost: float
    discount: float
    ratio: float
    row_count: int
    schema_version: int
    status: AdaptiveExposureReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExposureReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExposureReservationStatus) -> bool:
        match self.status:
            case AdaptiveExposureReservationStatus.PLANNED:
                match next_:
                    case AdaptiveExposureReservationStatus.COMPLETED | AdaptiveExposureReservationStatus.CANCELLED:
                        return True
                return False
            case AdaptiveExposureReservationStatus.SCHEDULED:
                return next_ == AdaptiveExposureReservationStatus.COMPLETED
            case AdaptiveExposureReservationStatus.IN_PROGRESS:
                return next_ == AdaptiveExposureReservationStatus.COMPLETED
            case AdaptiveExposureReservationStatus.COMPLETED:
                match next_:
                    case AdaptiveExposureReservationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExposureReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive exposure reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'adaptive exposure reservation'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.row_count) * self.discount, 2)

    def copy(self) -> AdaptiveExposureReservation:
        return AdaptiveExposureReservation(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            currency=self.currency,
            checksum=self.checksum,
            cost=self.cost,
            discount=self.discount,
            ratio=self.ratio,
            row_count=self.row_count,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_exposure_reservation(code: str, label: str) -> AdaptiveExposureReservation:
    """Starts a adaptive exposure reservation in status planned."""
    return AdaptiveExposureReservation(
        code=code,
        label=label,
        bytes_scanned=0,
        attempts=0,
        currency="",
        checksum="",
        cost=0.0,
        discount=0.0,
        ratio=0.0,
        row_count=0,
        schema_version=0,
        status=AdaptiveExposureReservationStatus.PLANNED,
    )


class AdaptiveExposureReservationRule(Protocol):
    """A rule a adaptive exposure reservation must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExposureReservation) -> list[str]: ...


@dataclass
class AdaptiveExposureReservationCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExposureReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExposureReservationRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveExposureReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExposureReservationAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveExposureReservation) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExposureReservationValidator:
    """Runs every rule of a adaptive exposure reservation."""

    rules: list[AdaptiveExposureReservationRule]

    def validate(self, item: AdaptiveExposureReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExposureReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExposureReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_exposure_reservation_validator() -> AdaptiveExposureReservationValidator:
    return AdaptiveExposureReservationValidator(
        rules=[AdaptiveExposureReservationCodeLengthRule(max_length=3600), AdaptiveExposureReservationRequiredLabelRule(message="adaptive exposure reservation needs this field"), AdaptiveExposureReservationAttemptsRangeRule(min=64, max=120)],
    )


class AdaptiveExposureReservationModifier(Protocol):
    """One step of the adaptive exposure reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float: ...


@dataclass
class PercentAdaptiveExposureReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveExposureReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelAdaptiveExposureReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveExposureReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExposureReservationBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumAdaptiveExposureReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExposureReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveExposureReservationEngine:
    """Runs the adaptive exposure reservation steps in order and keeps a trace of each."""

    steps: list[AdaptiveExposureReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveExposureReservation) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[AdaptiveExposureReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_exposure_reservation_engine(flags: Registry) -> AdaptiveExposureReservationEngine:
    return AdaptiveExposureReservationEngine(
        steps=[PercentAdaptiveExposureReservationAdjuster(percent=-16.0), TieredAdaptiveExposureReservationAdjuster(bounds=[1487.0, 6827.0, 7637.0], rates=[1.12, 1.12, 1.15]), LabelAdaptiveExposureReservationAdjuster(factors={"central": 1.06, "online": 1.15}), FlaggedAdaptiveExposureReservationAdjuster(flags=flags, flag="adaptive-exposure-reservation-adaptive", percent=-1.8), AdaptiveExposureReservationBytesScannedOffsetAdjuster(weight=0.76), MinimumAdaptiveExposureReservationAdjuster(minimum=43.4)],
        trace=[],
        floor=4.2,
        ceiling=11767.5,
    )


@dataclass
class AdaptiveExposureReservationView:
    """How screens and exports show a adaptive exposure reservation."""

    code_text: str
    label: str
    bytes_scanned: str
    attempts_text: str
    currency_text: str
    checksum: str
    cost: str
    discount_text: str
    ratio: str
    row_count_text: str
    schema_version: str
    status_label: str


def to_adaptive_exposure_reservation_view(item: AdaptiveExposureReservation) -> AdaptiveExposureReservationView:
    return AdaptiveExposureReservationView(
        code_text=item.code,
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        attempts_text=str(item.attempts),
        currency_text=truncate(item.currency, 64),
        checksum=item.checksum,
        cost=format(item.cost, ".2f"),
        discount_text=format(item.discount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        row_count_text=str(item.row_count),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_exposure_reservation_views(
    items: list[AdaptiveExposureReservation],
) -> list[AdaptiveExposureReservationView]:
    views: list[AdaptiveExposureReservationView] = []
    for item in items:
        views.append(to_adaptive_exposure_reservation_view(item))
    return views


def sum_adaptive_exposure_reservation_view(view: AdaptiveExposureReservationView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_attempts = int(view.attempts_text)
    parsed_cost = float(view.cost)
    return float(parsed_bytes_scanned) + float(parsed_attempts) + parsed_cost


def normalize_adaptive_exposure_reservation_code(code: str) -> str:
    """Puts a adaptive exposure reservation code in its canonical AER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AER-"):
        return clean
    return f"AER-{clean.replace(' ', '-')}"


def adaptive_exposure_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81741.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_exposure_reservation(score: float) -> str:
    """Names the band a adaptive exposure reservation score falls in."""
    if score < 2.3:
        return "minimal"
    if score < 57.3:
        return "critical"
    if score < 66.0:
        return "elevated"
    if score < 84.2:
        return "ok"
    return "low"


def merge_adaptive_exposure_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
