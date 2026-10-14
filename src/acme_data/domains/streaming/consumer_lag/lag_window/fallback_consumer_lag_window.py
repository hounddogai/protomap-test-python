"""Fallback consumer lag windows: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.checkpoint.primary_schema_budget import (
    PrimarySchemaBudget,
    primary_schema_budget_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class FallbackConsumerLagWindowStatus(StrEnum):
    """Where a fallback consumer lag window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackConsumerLagWindow:
    """A fallback consumer lag window. Its code is unique within a tenant."""

    code: str
    label: str
    watermark: int
    notes: str
    ceiling: float
    accuracy: float
    job_id: str
    owner_team: str
    attributes: dict[str, str]
    weight: float
    maximum: float
    status: FallbackConsumerLagWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsumerLagWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackConsumerLagWindowStatus) -> bool:
        match self.status:
            case FallbackConsumerLagWindowStatus.DRAFT:
                match next_:
                    case FallbackConsumerLagWindowStatus.PENDING | FallbackConsumerLagWindowStatus.CLOSED:
                        return True
                return False
            case FallbackConsumerLagWindowStatus.PENDING:
                return next_ == FallbackConsumerLagWindowStatus.ACTIVE or next_ == FallbackConsumerLagWindowStatus.SUSPENDED
            case FallbackConsumerLagWindowStatus.ACTIVE:
                match next_:
                    case FallbackConsumerLagWindowStatus.CLOSED:
                        return True
                return False
            case FallbackConsumerLagWindowStatus.SUSPENDED:
                return next_ == FallbackConsumerLagWindowStatus.CLOSED
        return False

    def move_to(self, next_: FallbackConsumerLagWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consumer lag window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(self.maximum * float(self.watermark), 2)

    def copy(self) -> FallbackConsumerLagWindow:
        return FallbackConsumerLagWindow(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            notes=self.notes,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            job_id=self.job_id,
            owner_team=self.owner_team,
            attributes=self.attributes,
            weight=self.weight,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_consumer_lag_window(code: str, label: str) -> FallbackConsumerLagWindow:
    """Starts a fallback consumer lag window in status draft."""
    return FallbackConsumerLagWindow(
        code=code,
        label=label,
        watermark=0,
        notes="",
        ceiling=0.0,
        accuracy=0.0,
        job_id="",
        owner_team="",
        attributes={},
        weight=0.0,
        maximum=0.0,
        status=FallbackConsumerLagWindowStatus.DRAFT,
    )


class FallbackConsumerLagWindowRule(Protocol):
    """A rule a fallback consumer lag window must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsumerLagWindow) -> list[str]: ...


@dataclass
class FallbackConsumerLagWindowWeightRangeRule:
    min: float
    max: float

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConsumerLagWindowLabelLengthRule:
    max_length: int

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsumerLagWindowRequiredCodeRule:
    message: str

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsumerLagWindowRequiredNotesRule:
    message: str

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsumerLagWindowCodePrefixRule:
    prefix: str

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackConsumerLagWindowCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackConsumerLagWindow) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConsumerLagWindowValidator:
    """Runs every rule of a fallback consumer lag window."""

    rules: list[FallbackConsumerLagWindowRule]

    def validate(self, item: FallbackConsumerLagWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConsumerLagWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsumerLagWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consumer_lag_window_validator() -> FallbackConsumerLagWindowValidator:
    return FallbackConsumerLagWindowValidator(
        rules=[FallbackConsumerLagWindowWeightRangeRule(min=2.9, max=3708.5), FallbackConsumerLagWindowLabelLengthRule(max_length=255), FallbackConsumerLagWindowRequiredCodeRule(message="fallback consumer lag window needs an entry"), FallbackConsumerLagWindowRequiredNotesRule(message="fallback consumer lag window needs an entry"), FallbackConsumerLagWindowCodePrefixRule(prefix="ACM"), FallbackConsumerLagWindowCeilingRangeRule(min=7.7, max=4987.0)],
    )


class FallbackConsumerLagWindowAdjuster(Protocol):
    """One step of the fallback consumer lag window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConsumerLagWindow, value: float) -> float: ...


@dataclass
class OwnerTeamFallbackConsumerLagWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: FallbackConsumerLagWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackConsumerLagWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConsumerLagWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackConsumerLagWindowMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: FallbackConsumerLagWindow, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class FallbackConsumerLagWindowEngine:
    """Runs the fallback consumer lag window steps in order and keeps a trace of each."""

    steps: list[FallbackConsumerLagWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackConsumerLagWindow) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackConsumerLagWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_consumer_lag_window_engine() -> FallbackConsumerLagWindowEngine:
    return FallbackConsumerLagWindowEngine(
        steps=[OwnerTeamFallbackConsumerLagWindowAdjuster(factors={"west": 1.28}), TieredFallbackConsumerLagWindowAdjuster(bounds=[373.0, 5000.0, 6081.0, 6908.0], rates=[0.88, 0.8, 0.94, 0.92]), FallbackConsumerLagWindowMaximumOffsetAdjuster(weight=1.32)],
        trace=[],
        floor=4.5,
        ceiling=2883.5,
    )


@dataclass
class FallbackConsumerLagWindowView:
    """How screens and exports show a fallback consumer lag window."""

    code_text: str
    label: str
    watermark: str
    notes: str
    ceiling_text: str
    accuracy: str
    job_id_text: str
    owner_team_text: str
    weight: str
    maximum: str
    status_label: str


def to_fallback_consumer_lag_window_view(item: FallbackConsumerLagWindow) -> FallbackConsumerLagWindowView:
    return FallbackConsumerLagWindowView(
        code_text=truncate(item.code, 80),
        label=item.label,
        watermark=str(item.watermark),
        notes=item.notes,
        ceiling_text=format(item.ceiling, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        job_id_text=item.job_id,
        owner_team_text=item.owner_team,
        weight=format(item.weight, ".2f"),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_consumer_lag_window_views(
    items: list[FallbackConsumerLagWindow],
) -> list[FallbackConsumerLagWindowView]:
    views: list[FallbackConsumerLagWindowView] = []
    for item in items:
        views.append(to_fallback_consumer_lag_window_view(item))
    return views


def sum_fallback_consumer_lag_window_view(view: FallbackConsumerLagWindowView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_ceiling = float(view.ceiling_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_watermark) + parsed_ceiling + parsed_accuracy


def fallback_consumer_lag_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6554.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6554.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_consumer_lag_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_consumer_lag_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_schema_budgets_for_window(items: list[PrimarySchemaBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_consumer_lag_windows_from_budget(
    items: list[PrimarySchemaBudget],
) -> list[FallbackConsumerLagWindow]:
    out: list[FallbackConsumerLagWindow] = []
    for item in items:
        derived = new_fallback_consumer_lag_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_fallback_consumer_lag_window(item: FallbackConsumerLagWindow) -> str:
    return primary_schema_budget_bucket(item.net_volume())
