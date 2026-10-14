"""Seasonal budget overrides: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.assignment.idle_cluster_assignment import idle_cluster_assignment_weight
from acme_data.domains.costops.idle_cluster.assignment.regional_idle_cluster_bundle import RegionalIdleClusterBundle
from acme_data.domains.costops.query_cost.profile.query_cost_schedule import QueryCostSchedule
from acme_data.domains.costops.query_cost.profile.rolling_query_cost_policy import (
    normalize_rolling_query_cost_policy_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SeasonalBudgetOverrideStatus(StrEnum):
    """Where a seasonal budget override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalBudgetOverride:
    """A seasonal budget override as the budget team keeps it."""

    code: str
    label: str
    source: str
    unit: str
    minimum: float
    title: str
    row_count: int
    phone: str
    pinned: bool
    score: float
    summary: str
    status: SeasonalBudgetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBudgetOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBudgetOverrideStatus) -> bool:
        match self.status:
            case SeasonalBudgetOverrideStatus.OPEN:
                return next_ == SeasonalBudgetOverrideStatus.IN_REVIEW
            case SeasonalBudgetOverrideStatus.IN_REVIEW:
                return next_ == SeasonalBudgetOverrideStatus.RESOLVED or next_ == SeasonalBudgetOverrideStatus.REOPENED
            case SeasonalBudgetOverrideStatus.RESOLVED:
                return next_ == SeasonalBudgetOverrideStatus.REOPENED or next_ == SeasonalBudgetOverrideStatus.ARCHIVED
            case SeasonalBudgetOverrideStatus.REOPENED:
                match next_:
                    case SeasonalBudgetOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBudgetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal budget override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_load(self) -> float:
        return round(float(self.row_count) + self.score, 2)

    def copy(self) -> SeasonalBudgetOverride:
        return SeasonalBudgetOverride(
            code=self.code,
            label=self.label,
            source=self.source,
            unit=self.unit,
            minimum=self.minimum,
            title=self.title,
            row_count=self.row_count,
            phone=self.phone,
            pinned=self.pinned,
            score=self.score,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_budget_override(code: str, label: str) -> SeasonalBudgetOverride:
    """Starts a seasonal budget override in status open."""
    return SeasonalBudgetOverride(
        code=code,
        label=label,
        source="",
        unit="",
        minimum=0.0,
        title="",
        row_count=0,
        phone="",
        pinned=False,
        score=0.0,
        summary="",
        status=SeasonalBudgetOverrideStatus.OPEN,
    )


class SeasonalBudgetOverrideRule(Protocol):
    """A rule a seasonal budget override must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBudgetOverride) -> list[str]: ...


@dataclass
class SeasonalBudgetOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBudgetOverride) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class SeasonalBudgetOverridePinnedGuardRule:
    limit: float

    def check(self, item: SeasonalBudgetOverride) -> list[str]:
        if item.pinned and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class SeasonalBudgetOverrideMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBudgetOverride) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class SeasonalBudgetOverrideRequiredLabelRule:
    message: str

    def check(self, item: SeasonalBudgetOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetOverrideLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalBudgetOverride) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBudgetOverrideValidator:
    """Runs every rule of a seasonal budget override."""

    rules: list[SeasonalBudgetOverrideRule]

    def validate(self, item: SeasonalBudgetOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalBudgetOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBudgetOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_budget_override_validator() -> SeasonalBudgetOverrideValidator:
    return SeasonalBudgetOverrideValidator(
        rules=[SeasonalBudgetOverrideScoreRangeRule(min=8.0, max=1624.6), SeasonalBudgetOverridePinnedGuardRule(limit=7.5), SeasonalBudgetOverrideMinimumRangeRule(min=9.4, max=3586.8), SeasonalBudgetOverrideRequiredLabelRule(message="seasonal budget override needs a value"), SeasonalBudgetOverrideLabelLengthRule(max_length=255)],
    )


class SeasonalBudgetOverrideAdjuster(Protocol):
    """One step of the seasonal budget override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float: ...


@dataclass
class TieredSeasonalBudgetOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalBudgetOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalBudgetOverrideMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CapSeasonalBudgetOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalBudgetOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalBudgetOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalBudgetOverrideEngine:
    """Runs the seasonal budget override steps in order and keeps a trace of each."""

    steps: list[SeasonalBudgetOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalBudgetOverride) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalBudgetOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_budget_override_engine(flags: Registry) -> SeasonalBudgetOverrideEngine:
    return SeasonalBudgetOverrideEngine(
        steps=[TieredSeasonalBudgetOverrideAdjuster(bounds=[3389.0, 4814.0, 7050.0, 8437.0], rates=[0.94, 0.94, 1.03, 1.0]), FlaggedSeasonalBudgetOverrideAdjuster(flags=flags, flag="seasonal-budget-override-weighted", percent=-1.3), SeasonalBudgetOverrideMinimumOffsetAdjuster(weight=0.94), CapSeasonalBudgetOverrideAdjuster(cap=40534.0), PercentSeasonalBudgetOverrideAdjuster(percent=-11.6)],
        trace=[],
        floor=2.9,
        ceiling=85963.8,
    )


def seasonal_budget_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_seasonal_budget_override(score: float) -> str:
    """Names the band a seasonal budget override score falls in."""
    if score < 10.6:
        return "ok"
    if score < 47.2:
        return "critical"
    if score < 87.8:
        return "low"
    return "minimal"


def summarize_regional_idle_cluster_bundles_for_override(
    items: list[RegionalIdleClusterBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_seasonal_budget_overrides_from_bundle(
    items: list[RegionalIdleClusterBundle],
) -> list[SeasonalBudgetOverride]:
    out: list[SeasonalBudgetOverride] = []
    for item in items:
        derived = new_seasonal_budget_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_seasonal_budget_override(item: SeasonalBudgetOverride) -> float:
    return idle_cluster_assignment_weight(5, True)


def summarize_query_cost_schedules_for_override(items: list[QueryCostSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_seasonal_budget_overrides_from_schedule(items: list[QueryCostSchedule]) -> list[SeasonalBudgetOverride]:
    out: list[SeasonalBudgetOverride] = []
    for item in items:
        derived = new_seasonal_budget_override(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_seasonal_budget_override(item: SeasonalBudgetOverride) -> str:
    return normalize_rolling_query_cost_policy_code(item.code)
