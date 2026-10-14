"""Exposure preferences: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ExposurePreferenceStatus(StrEnum):
    """Where a exposure preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposurePreference:
    """A exposure preference. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    checksum: str
    priority: int
    duration_minutes: int
    rate: float
    model_id: str
    reviewer: str
    sample_rate: float
    unit: str
    status: ExposurePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposurePreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposurePreferenceStatus) -> bool:
        match self.status:
            case ExposurePreferenceStatus.OPEN:
                return next_ == ExposurePreferenceStatus.RESOLVED or next_ == ExposurePreferenceStatus.ARCHIVED
            case ExposurePreferenceStatus.IN_REVIEW:
                return next_ == ExposurePreferenceStatus.REOPENED or next_ == ExposurePreferenceStatus.ARCHIVED
            case ExposurePreferenceStatus.RESOLVED:
                return next_ == ExposurePreferenceStatus.REOPENED
            case ExposurePreferenceStatus.REOPENED:
                return next_ == ExposurePreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: ExposurePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.sample_rate - self.rate, 2)

    def copy(self) -> ExposurePreference:
        return ExposurePreference(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            checksum=self.checksum,
            priority=self.priority,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            model_id=self.model_id,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_exposure_preference(code: str, name: str) -> ExposurePreference:
    """Starts a exposure preference in status open."""
    return ExposurePreference(
        code=code,
        name=name,
        schema_version=0,
        checksum="",
        priority=0,
        duration_minutes=0,
        rate=0.0,
        model_id="",
        reviewer="",
        sample_rate=0.0,
        unit="",
        status=ExposurePreferenceStatus.OPEN,
    )


class ExposurePreferenceRule(Protocol):
    """A rule a exposure preference must pass. Check returns its problems, or none."""

    def check(self, item: ExposurePreference) -> list[str]: ...


@dataclass
class ExposurePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ExposurePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePreferenceRequiredModelIdRule:
    message: str

    def check(self, item: ExposurePreference) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposurePreferenceModelIdLengthRule:
    max_length: int

    def check(self, item: ExposurePreference) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposurePreferenceRateRangeRule:
    min: float
    max: float

    def check(self, item: ExposurePreference) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ExposurePreferenceDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ExposurePreference) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ExposurePreferenceValidator:
    """Runs every rule of a exposure preference."""

    rules: list[ExposurePreferenceRule]

    def validate(self, item: ExposurePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposurePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposurePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_preference_validator() -> ExposurePreferenceValidator:
    return ExposurePreferenceValidator(
        rules=[ExposurePreferenceCodeLengthRule(max_length=64), ExposurePreferenceRequiredModelIdRule(message="exposure preference needs a value"), ExposurePreferenceModelIdLengthRule(max_length=255), ExposurePreferenceRateRangeRule(min=3.5, max=3680.6), ExposurePreferenceDurationMinutesRangeRule(min=80, max=1000)],
    )


class ExposurePreferenceFactor(Protocol):
    """One step of the exposure preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposurePreference, value: float) -> float: ...


@dataclass
class CapExposurePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposurePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitExposurePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ExposurePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposurePreferenceSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ExposurePreference, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class ExposurePreferenceEngine:
    """Runs the exposure preference steps in order and keeps a trace of each."""

    steps: list[ExposurePreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposurePreference) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposurePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_preference_engine() -> ExposurePreferenceEngine:
    return ExposurePreferenceEngine(
        steps=[CapExposurePreferenceAdjuster(cap=27232.0), UnitExposurePreferenceAdjuster(factors={"north": 1.15, "west": 1.36}), ExposurePreferenceSampleRateOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=0.3,
        ceiling=75189.7,
    )


@dataclass
class ExposurePreferenceView:
    """How screens and exports show a exposure preference."""

    code: str
    name: str
    schema_version: str
    checksum_text: str
    priority: str
    duration_minutes_text: str
    rate: str
    model_id: str
    reviewer: str
    sample_rate: str
    unit: str
    status_label: str


def to_exposure_preference_view(item: ExposurePreference) -> ExposurePreferenceView:
    return ExposurePreferenceView(
        code=item.code,
        name=item.name,
        schema_version=str(item.schema_version),
        checksum_text=item.checksum,
        priority=str(item.priority),
        duration_minutes_text=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        model_id=truncate(item.model_id, 64),
        reviewer=truncate(item.reviewer, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        unit=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_preference_views(items: list[ExposurePreference]) -> list[ExposurePreferenceView]:
    views: list[ExposurePreferenceView] = []
    for item in items:
        views.append(to_exposure_preference_view(item))
    return views


def sum_exposure_preference_view(view: ExposurePreferenceView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_priority = int(view.priority)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_schema_version) + float(parsed_priority) + float(parsed_duration_minutes)


def exposure_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_exposure_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
