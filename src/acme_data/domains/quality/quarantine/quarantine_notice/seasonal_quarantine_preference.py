"""Seasonal quarantine preferences: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.adaptive_set_slot.default_rule_set_forecast import (
    default_rule_set_forecast_bucket,
)
from acme_data.domains.quality.rule_set.adaptive_set_slot.regional_rule_set_slot import RegionalRuleSetSlot
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalQuarantinePreferenceStatus(StrEnum):
    """Where a seasonal quarantine preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalQuarantinePreference:
    """A seasonal quarantine preference. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    job_id: str
    locale: str
    cost: float
    status: SeasonalQuarantinePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQuarantinePreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQuarantinePreferenceStatus) -> bool:
        match self.status:
            case SeasonalQuarantinePreferenceStatus.IDLE:
                return next_ == SeasonalQuarantinePreferenceStatus.READY or next_ == SeasonalQuarantinePreferenceStatus.STOPPED
            case SeasonalQuarantinePreferenceStatus.WARMING:
                match next_:
                    case SeasonalQuarantinePreferenceStatus.DRAINING:
                        return True
                return False
            case SeasonalQuarantinePreferenceStatus.READY:
                match next_:
                    case SeasonalQuarantinePreferenceStatus.STOPPED:
                        return True
                return False
            case SeasonalQuarantinePreferenceStatus.DRAINING:
                return next_ == SeasonalQuarantinePreferenceStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalQuarantinePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal quarantine preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> SeasonalQuarantinePreference:
        return SeasonalQuarantinePreference(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            job_id=self.job_id,
            locale=self.locale,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_quarantine_preference(code: str, title: str) -> SeasonalQuarantinePreference:
    """Starts a seasonal quarantine preference in status idle."""
    return SeasonalQuarantinePreference(
        code=code,
        title=title,
        attributes={},
        job_id="",
        locale="",
        cost=0.0,
        status=SeasonalQuarantinePreferenceStatus.IDLE,
    )


class SeasonalQuarantinePreferenceRule(Protocol):
    """A rule a seasonal quarantine preference must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQuarantinePreference) -> list[str]: ...


@dataclass
class SeasonalQuarantinePreferenceTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantinePreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantinePreferenceRequiredLocaleRule:
    message: str

    def check(self, item: SeasonalQuarantinePreference) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQuarantinePreferenceCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalQuarantinePreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQuarantinePreferenceRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQuarantinePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQuarantinePreferenceValidator:
    """Runs every rule of a seasonal quarantine preference."""

    rules: list[SeasonalQuarantinePreferenceRule]

    def validate(self, item: SeasonalQuarantinePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalQuarantinePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQuarantinePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_quarantine_preference_validator() -> SeasonalQuarantinePreferenceValidator:
    return SeasonalQuarantinePreferenceValidator(
        rules=[SeasonalQuarantinePreferenceTitleLengthRule(max_length=255), SeasonalQuarantinePreferenceRequiredLocaleRule(message="seasonal quarantine preference needs an entry"), SeasonalQuarantinePreferenceCodeLengthRule(max_length=64), SeasonalQuarantinePreferenceRequiredCodeRule(message="seasonal quarantine preference needs this field")],
    )


class SeasonalQuarantinePreferenceFactor(Protocol):
    """One step of the seasonal quarantine preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQuarantinePreference, value: float) -> float: ...


@dataclass
class TieredSeasonalQuarantinePreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQuarantinePreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalQuarantinePreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalQuarantinePreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalQuarantinePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQuarantinePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalQuarantinePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalQuarantinePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalQuarantinePreferenceEngine:
    """Runs the seasonal quarantine preference steps in order and keeps a trace of each."""

    steps: list[SeasonalQuarantinePreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalQuarantinePreference) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SeasonalQuarantinePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_quarantine_preference_engine() -> SeasonalQuarantinePreferenceEngine:
    return SeasonalQuarantinePreferenceEngine(
        steps=[TieredSeasonalQuarantinePreferenceAdjuster(bounds=[7024.0, 7172.0], rates=[0.9, 0.88]), CapSeasonalQuarantinePreferenceAdjuster(cap=13296.0), PercentSeasonalQuarantinePreferenceAdjuster(percent=10.0), RoundingSeasonalQuarantinePreferenceAdjuster(step=0.25)],
        trace=[],
        floor=2.3,
        ceiling=84555.0,
    )


def seasonal_quarantine_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def seasonal_quarantine_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_quarantine_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-quarantine-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_quarantine_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_rule_set_slots_for_preference(items: list[RegionalRuleSetSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_quarantine_preferences_from_slot(
    items: list[RegionalRuleSetSlot],
) -> list[SeasonalQuarantinePreference]:
    out: list[SeasonalQuarantinePreference] = []
    for item in items:
        derived = new_seasonal_quarantine_preference(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_seasonal_quarantine_preference(item: SeasonalQuarantinePreference) -> str:
    return default_rule_set_forecast_bucket(item.measured_value())
