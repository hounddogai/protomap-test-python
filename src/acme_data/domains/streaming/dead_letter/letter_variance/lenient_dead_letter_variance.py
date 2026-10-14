"""Lenient dead letter variances: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class LenientDeadLetterVarianceStatus(StrEnum):
    """Where a lenient dead letter variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientDeadLetterVariance:
    """One lenient dead letter variance, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    window_days: int
    label: str
    status: LenientDeadLetterVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterVarianceStatus) -> bool:
        match self.status:
            case LenientDeadLetterVarianceStatus.IDLE:
                match next_:
                    case LenientDeadLetterVarianceStatus.WARMING | LenientDeadLetterVarianceStatus.DRAINING:
                        return True
                return False
            case LenientDeadLetterVarianceStatus.WARMING:
                return next_ == LenientDeadLetterVarianceStatus.READY or next_ == LenientDeadLetterVarianceStatus.DRAINING
            case LenientDeadLetterVarianceStatus.READY:
                return next_ == LenientDeadLetterVarianceStatus.STOPPED
            case LenientDeadLetterVarianceStatus.DRAINING:
                match next_:
                    case LenientDeadLetterVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeadLetterVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient dead letter variance'} {self.code}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> LenientDeadLetterVariance:
        return LenientDeadLetterVariance(
            code=self.code,
            name=self.name,
            country=self.country,
            window_days=self.window_days,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_dead_letter_variance(code: str, name: str) -> LenientDeadLetterVariance:
    """Starts a lenient dead letter variance in status idle."""
    return LenientDeadLetterVariance(
        code=code,
        name=name,
        country="",
        window_days=0,
        label="",
        status=LenientDeadLetterVarianceStatus.IDLE,
    )


class LenientDeadLetterVarianceRule(Protocol):
    """A rule a lenient dead letter variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterVariance) -> list[str]: ...


@dataclass
class LenientDeadLetterVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class LenientDeadLetterVarianceNameLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterVarianceLabelLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterVarianceCountryLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterVarianceRequiredLabelRule:
    message: str

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterVarianceRequiredCodeRule:
    message: str

    def check(self, item: LenientDeadLetterVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterVarianceValidator:
    """Runs every rule of a lenient dead letter variance."""

    rules: list[LenientDeadLetterVarianceRule]

    def validate(self, item: LenientDeadLetterVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDeadLetterVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_variance_validator() -> LenientDeadLetterVarianceValidator:
    return LenientDeadLetterVarianceValidator(
        rules=[LenientDeadLetterVarianceAllowedCodeRule(allowed=["scheduled"]), LenientDeadLetterVarianceNameLengthRule(max_length=16), LenientDeadLetterVarianceLabelLengthRule(max_length=1000), LenientDeadLetterVarianceCountryLengthRule(max_length=64), LenientDeadLetterVarianceRequiredLabelRule(message="lenient dead letter variance needs a value"), LenientDeadLetterVarianceRequiredCodeRule(message="lenient dead letter variance needs this field")],
    )


class LenientDeadLetterVarianceAdjuster(Protocol):
    """One step of the lenient dead letter variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float: ...


@dataclass
class PercentLenientDeadLetterVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientDeadLetterVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientDeadLetterVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientDeadLetterVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientDeadLetterVarianceWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: LenientDeadLetterVariance, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class LenientDeadLetterVarianceEngine:
    """Runs the lenient dead letter variance steps in order and keeps a trace of each."""

    steps: list[LenientDeadLetterVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientDeadLetterVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDeadLetterVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_dead_letter_variance_engine(flags: Registry) -> LenientDeadLetterVarianceEngine:
    return LenientDeadLetterVarianceEngine(
        steps=[PercentLenientDeadLetterVarianceAdjuster(percent=17.1), CapLenientDeadLetterVarianceAdjuster(cap=4447.0), FlaggedLenientDeadLetterVarianceAdjuster(flags=flags, flag="lenient-dead-letter-variance-fallback", percent=-4.8), TieredLenientDeadLetterVarianceAdjuster(bounds=[1094.0, 1187.0, 5440.0, 8941.0], rates=[0.89, 1.03, 0.94, 0.93]), LenientDeadLetterVarianceWindowDaysOffsetAdjuster(weight=1.96)],
        trace=[],
        floor=1.4,
        ceiling=22278.7,
    )


@dataclass
class LenientDeadLetterVarianceView:
    """How screens and exports show a lenient dead letter variance."""

    code: str
    name: str
    country: str
    window_days: str
    label: str
    status_label: str


def to_lenient_dead_letter_variance_view(item: LenientDeadLetterVariance) -> LenientDeadLetterVarianceView:
    return LenientDeadLetterVarianceView(
        code=item.code,
        name=item.name,
        country=item.country,
        window_days=str(item.window_days),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dead_letter_variance_views(
    items: list[LenientDeadLetterVariance],
) -> list[LenientDeadLetterVarianceView]:
    views: list[LenientDeadLetterVarianceView] = []
    for item in items:
        views.append(to_lenient_dead_letter_variance_view(item))
    return views


def sum_lenient_dead_letter_variance_view(view: LenientDeadLetterVarianceView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


def lenient_dead_letter_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83723.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83723.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_dead_letter_variance(score: float) -> str:
    """Names the band a lenient dead letter variance score falls in."""
    if score < 88.7:
        return "minimal"
    if score < 95.2:
        return "high"
    return "medium"


def merge_lenient_dead_letter_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_dead_letter_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
