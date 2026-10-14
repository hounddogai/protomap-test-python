"""Regional glossary term reservations: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RegionalGlossaryTermReservationStatus(StrEnum):
    """Where a regional glossary term reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalGlossaryTermReservation:
    """A regional glossary term reservation. Its code is unique within a tenant."""

    code: str
    label: str
    region: str
    row_count: int
    rate: float
    job_id: str
    status: RegionalGlossaryTermReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGlossaryTermReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalGlossaryTermReservationStatus) -> bool:
        match self.status:
            case RegionalGlossaryTermReservationStatus.IDLE:
                return next_ == RegionalGlossaryTermReservationStatus.STOPPED
            case RegionalGlossaryTermReservationStatus.WARMING:
                match next_:
                    case RegionalGlossaryTermReservationStatus.STOPPED:
                        return True
                return False
            case RegionalGlossaryTermReservationStatus.READY:
                return next_ == RegionalGlossaryTermReservationStatus.STOPPED
            case RegionalGlossaryTermReservationStatus.DRAINING:
                match next_:
                    case RegionalGlossaryTermReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGlossaryTermReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional glossary term reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional glossary term reservation'} {self.code}"

    def projected_value(self) -> float:
        return round(self.rate * float(self.row_count), 2)

    def copy(self) -> RegionalGlossaryTermReservation:
        return RegionalGlossaryTermReservation(
            code=self.code,
            label=self.label,
            region=self.region,
            row_count=self.row_count,
            rate=self.rate,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_glossary_term_reservation(code: str, label: str) -> RegionalGlossaryTermReservation:
    """Starts a regional glossary term reservation in status idle."""
    return RegionalGlossaryTermReservation(
        code=code,
        label=label,
        region="",
        row_count=0,
        rate=0.0,
        job_id="",
        status=RegionalGlossaryTermReservationStatus.IDLE,
    )


class RegionalGlossaryTermReservationRule(Protocol):
    """A rule a regional glossary term reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]: ...


@dataclass
class RegionalGlossaryTermReservationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGlossaryTermReservationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalGlossaryTermReservationJobIdLengthRule:
    max_length: int

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGlossaryTermReservationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalGlossaryTermReservationLabelLengthRule:
    max_length: int

    def check(self, item: RegionalGlossaryTermReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGlossaryTermReservationValidator:
    """Runs every rule of a regional glossary term reservation."""

    rules: list[RegionalGlossaryTermReservationRule]

    def validate(self, item: RegionalGlossaryTermReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGlossaryTermReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGlossaryTermReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_glossary_term_reservation_validator() -> RegionalGlossaryTermReservationValidator:
    return RegionalGlossaryTermReservationValidator(
        rules=[RegionalGlossaryTermReservationCodeLengthRule(max_length=80), RegionalGlossaryTermReservationRowCountRangeRule(min=64, max=255), RegionalGlossaryTermReservationJobIdLengthRule(max_length=86400), RegionalGlossaryTermReservationCodePrefixRule(prefix="REF"), RegionalGlossaryTermReservationLabelLengthRule(max_length=255)],
    )


class RegionalGlossaryTermReservationFactor(Protocol):
    """One step of the regional glossary term reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float: ...


@dataclass
class RegionRegionalGlossaryTermReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalGlossaryTermReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalGlossaryTermReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalGlossaryTermReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalGlossaryTermReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGlossaryTermReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalGlossaryTermReservationEngine:
    """Runs the regional glossary term reservation steps in order and keeps a trace of each."""

    steps: list[RegionalGlossaryTermReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalGlossaryTermReservation) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalGlossaryTermReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_glossary_term_reservation_engine(flags: Registry) -> RegionalGlossaryTermReservationEngine:
    return RegionalGlossaryTermReservationEngine(
        steps=[RegionRegionalGlossaryTermReservationAdjuster(factors={"north": 0.95}), FlaggedRegionalGlossaryTermReservationAdjuster(flags=flags, flag="regional-glossary-term-reservation-manual", percent=-5.2), TieredRegionalGlossaryTermReservationAdjuster(bounds=[6553.0, 7266.0, 8382.0], rates=[1.16, 0.99, 1.12]), MinimumRegionalGlossaryTermReservationAdjuster(minimum=6.2), CapRegionalGlossaryTermReservationAdjuster(cap=40718.0)],
        trace=[],
        floor=4.3,
        ceiling=4337.0,
    )


def classify_regional_glossary_term_reservation(score: float) -> str:
    """Names the band a regional glossary term reservation score falls in."""
    if score < 9.8:
        return "elevated"
    if score < 80.3:
        return "low"
    return "ok"


def merge_regional_glossary_term_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
