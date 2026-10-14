"""Default join path reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultJoinPathReservationStatus(StrEnum):
    """Where a default join path reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultJoinPathReservation:
    """The record of a default join path reservation and its current status."""

    code: str
    label: str
    ratio: float
    channel: str
    floor_value: float
    locale: str
    ends_at: int
    summary: str
    status: DefaultJoinPathReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultJoinPathReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultJoinPathReservationStatus) -> bool:
        match self.status:
            case DefaultJoinPathReservationStatus.REQUESTED:
                match next_:
                    case DefaultJoinPathReservationStatus.GRANTED | DefaultJoinPathReservationStatus.REVOKED:
                        return True
                return False
            case DefaultJoinPathReservationStatus.GRANTED:
                return next_ == DefaultJoinPathReservationStatus.REVOKED or next_ == DefaultJoinPathReservationStatus.EXPIRED
            case DefaultJoinPathReservationStatus.REVOKED:
                match next_:
                    case DefaultJoinPathReservationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultJoinPathReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default join path reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * self.ratio, 2)

    def copy(self) -> DefaultJoinPathReservation:
        return DefaultJoinPathReservation(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            channel=self.channel,
            floor_value=self.floor_value,
            locale=self.locale,
            ends_at=self.ends_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_join_path_reservation(code: str, label: str) -> DefaultJoinPathReservation:
    """Starts a default join path reservation in status requested."""
    return DefaultJoinPathReservation(
        code=code,
        label=label,
        ratio=0.0,
        channel="",
        floor_value=0.0,
        locale="",
        ends_at=0,
        summary="",
        status=DefaultJoinPathReservationStatus.REQUESTED,
    )


class DefaultJoinPathReservationRule(Protocol):
    """A rule a default join path reservation must pass. Check returns its problems, or none."""

    def check(self, item: DefaultJoinPathReservation) -> list[str]: ...


@dataclass
class DefaultJoinPathReservationCodeLengthRule:
    max_length: int

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultJoinPathReservationRequiredChannelRule:
    message: str

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultJoinPathReservationFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultJoinPathReservationRequiredCodeRule:
    message: str

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultJoinPathReservationLabelLengthRule:
    max_length: int

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultJoinPathReservationRatioRangeRule:
    min: float
    max: float

    def check(self, item: DefaultJoinPathReservation) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DefaultJoinPathReservationValidator:
    """Runs every rule of a default join path reservation."""

    rules: list[DefaultJoinPathReservationRule]

    def validate(self, item: DefaultJoinPathReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultJoinPathReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultJoinPathReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_join_path_reservation_validator() -> DefaultJoinPathReservationValidator:
    return DefaultJoinPathReservationValidator(
        rules=[DefaultJoinPathReservationCodeLengthRule(max_length=86400), DefaultJoinPathReservationRequiredChannelRule(message="default join path reservation needs an entry"), DefaultJoinPathReservationFloorValueRangeRule(min=3.9, max=4913.4), DefaultJoinPathReservationRequiredCodeRule(message="default join path reservation needs this field"), DefaultJoinPathReservationLabelLengthRule(max_length=32), DefaultJoinPathReservationRatioRangeRule(min=4.0, max=454.2)],
    )


class DefaultJoinPathReservationAdjuster(Protocol):
    """One step of the default join path reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultJoinPathReservation, value: float) -> float: ...


@dataclass
class MinimumDefaultJoinPathReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultJoinPathReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultJoinPathReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultJoinPathReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultJoinPathReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultJoinPathReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultJoinPathReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultJoinPathReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultJoinPathReservationEngine:
    """Runs the default join path reservation steps in order and keeps a trace of each."""

    steps: list[DefaultJoinPathReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultJoinPathReservation) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultJoinPathReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_join_path_reservation_engine() -> DefaultJoinPathReservationEngine:
    return DefaultJoinPathReservationEngine(
        steps=[MinimumDefaultJoinPathReservationAdjuster(minimum=32.8), RoundingDefaultJoinPathReservationAdjuster(step=0.1), PercentDefaultJoinPathReservationAdjuster(percent=-6.2), CapDefaultJoinPathReservationAdjuster(cap=48561.0)],
        trace=[],
        floor=1.7,
        ceiling=27999.7,
    )


@dataclass
class DefaultJoinPathReservationView:
    """How screens and exports show a default join path reservation."""

    code: str
    label: str
    ratio: str
    channel: str
    floor_value_text: str
    locale_text: str
    ends_at: str
    summary: str
    status_label: str


def to_default_join_path_reservation_view(item: DefaultJoinPathReservation) -> DefaultJoinPathReservationView:
    return DefaultJoinPathReservationView(
        code=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        channel=item.channel,
        floor_value_text=format(item.floor_value, ".2f"),
        locale_text=truncate(item.locale, 120),
        ends_at=str(item.ends_at),
        summary=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_default_join_path_reservation_views(
    items: list[DefaultJoinPathReservation],
) -> list[DefaultJoinPathReservationView]:
    views: list[DefaultJoinPathReservationView] = []
    for item in items:
        views.append(to_default_join_path_reservation_view(item))
    return views


def sum_default_join_path_reservation_view(view: DefaultJoinPathReservationView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_floor_value = float(view.floor_value_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_ratio + parsed_floor_value + float(parsed_ends_at)


def default_join_path_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_default_join_path_reservation(score: float) -> str:
    """Names the band a default join path reservation score falls in."""
    if score < 1.9:
        return "critical"
    if score < 18.1:
        return "medium"
    if score < 88.4:
        return "watch"
    return "ok"


def normalize_default_join_path_reservation_code(code: str) -> str:
    """Puts a default join path reservation code in its canonical DJPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DJPR-"):
        return clean
    return f"DJPR-{clean.replace(' ', '-')}"


def default_join_path_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
