"""Primary check run preferences: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.manifests.weighted_check_run_schedule import (
    WeightedCheckRunSchedule,
    weighted_check_run_schedule_bucket,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryCheckRunPreferenceStatus(StrEnum):
    """Where a primary check run preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryCheckRunPreference:
    """The record of a primary check run preference and its current status."""

    code: str
    label: str
    minimum: float
    pinned: bool
    region: str
    status: PrimaryCheckRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCheckRunPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCheckRunPreferenceStatus) -> bool:
        match self.status:
            case PrimaryCheckRunPreferenceStatus.DRAFT:
                match next_:
                    case PrimaryCheckRunPreferenceStatus.PENDING | PrimaryCheckRunPreferenceStatus.ACTIVE:
                        return True
                return False
            case PrimaryCheckRunPreferenceStatus.PENDING:
                return next_ == PrimaryCheckRunPreferenceStatus.CLOSED
            case PrimaryCheckRunPreferenceStatus.ACTIVE:
                match next_:
                    case PrimaryCheckRunPreferenceStatus.CLOSED:
                        return True
                return False
            case PrimaryCheckRunPreferenceStatus.SUSPENDED:
                return next_ == PrimaryCheckRunPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryCheckRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary check run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> PrimaryCheckRunPreference:
        return PrimaryCheckRunPreference(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            pinned=self.pinned,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_check_run_preference(code: str, label: str) -> PrimaryCheckRunPreference:
    """Starts a primary check run preference in status draft."""
    return PrimaryCheckRunPreference(
        code=code,
        label=label,
        minimum=0.0,
        pinned=False,
        region="",
        status=PrimaryCheckRunPreferenceStatus.DRAFT,
    )


class PrimaryCheckRunPreferenceRule(Protocol):
    """A rule a primary check run preference must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCheckRunPreference) -> list[str]: ...


@dataclass
class PrimaryCheckRunPreferenceRegionLengthRule:
    max_length: int

    def check(self, item: PrimaryCheckRunPreference) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCheckRunPreferencePinnedGuardRule:
    limit: float

    def check(self, item: PrimaryCheckRunPreference) -> list[str]:
        if item.pinned and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PrimaryCheckRunPreferenceAllowedRegionRule:
    allowed: list[str]

    def check(self, item: PrimaryCheckRunPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is inconsistent"]
        return []


@dataclass
class PrimaryCheckRunPreferenceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCheckRunPreference) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCheckRunPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCheckRunPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCheckRunPreferenceValidator:
    """Runs every rule of a primary check run preference."""

    rules: list[PrimaryCheckRunPreferenceRule]

    def validate(self, item: PrimaryCheckRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCheckRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCheckRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_check_run_preference_validator() -> PrimaryCheckRunPreferenceValidator:
    return PrimaryCheckRunPreferenceValidator(
        rules=[PrimaryCheckRunPreferenceRegionLengthRule(max_length=64), PrimaryCheckRunPreferencePinnedGuardRule(limit=6.8), PrimaryCheckRunPreferenceAllowedRegionRule(allowed=["seasonal"]), PrimaryCheckRunPreferenceMinimumRangeRule(min=9.9, max=3273.0), PrimaryCheckRunPreferenceCodePrefixRule(prefix="Q")],
    )


class PrimaryCheckRunPreferenceStep(Protocol):
    """One step of the primary check run preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float: ...


@dataclass
class PercentPrimaryCheckRunPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionPrimaryCheckRunPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryCheckRunPreferenceMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredPrimaryCheckRunPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryCheckRunPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCheckRunPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCheckRunPreferenceEngine:
    """Runs the primary check run preference steps in order and keeps a trace of each."""

    steps: list[PrimaryCheckRunPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryCheckRunPreference) -> float:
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

    def evaluate_all(self, items: list[PrimaryCheckRunPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_check_run_preference_engine() -> PrimaryCheckRunPreferenceEngine:
    return PrimaryCheckRunPreferenceEngine(
        steps=[PercentPrimaryCheckRunPreferenceAdjuster(percent=24.0), RegionPrimaryCheckRunPreferenceAdjuster(factors={"south": 0.97, "retail": 1.32, "east": 1.1}), PrimaryCheckRunPreferenceMinimumOffsetAdjuster(weight=0.2), TieredPrimaryCheckRunPreferenceAdjuster(bounds=[4758.0, 4912.0, 7632.0, 8225.0], rates=[0.98, 0.81, 0.92, 0.81]), CapPrimaryCheckRunPreferenceAdjuster(cap=1503.0)],
        trace=[],
        floor=2.2,
        ceiling=47868.6,
    )


@dataclass
class PrimaryCheckRunPreferenceView:
    """How screens and exports show a primary check run preference."""

    code: str
    label: str
    minimum_text: str
    pinned: str
    region: str
    status_label: str


def to_primary_check_run_preference_view(item: PrimaryCheckRunPreference) -> PrimaryCheckRunPreferenceView:
    return PrimaryCheckRunPreferenceView(
        code=truncate(item.code, 64),
        label=item.label,
        minimum_text=format(item.minimum, ".2f"),
        pinned=f"{item.pinned}",
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_primary_check_run_preference_views(
    items: list[PrimaryCheckRunPreference],
) -> list[PrimaryCheckRunPreferenceView]:
    views: list[PrimaryCheckRunPreferenceView] = []
    for item in items:
        views.append(to_primary_check_run_preference_view(item))
    return views


def sum_primary_check_run_preference_view(view: PrimaryCheckRunPreferenceView) -> float:
    parsed_minimum = float(view.minimum_text)
    return parsed_minimum


def primary_check_run_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67212.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67212.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_check_run_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_primary_check_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-check-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_check_run_schedules_for_preference(
    items: list[WeightedCheckRunSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_primary_check_run_preferences_from_schedule(
    items: list[WeightedCheckRunSchedule],
) -> list[PrimaryCheckRunPreference]:
    out: list[PrimaryCheckRunPreference] = []
    for item in items:
        derived = new_primary_check_run_preference(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_primary_check_run_preference(item: PrimaryCheckRunPreference) -> str:
    return weighted_check_run_schedule_bucket(item.measured_value())
