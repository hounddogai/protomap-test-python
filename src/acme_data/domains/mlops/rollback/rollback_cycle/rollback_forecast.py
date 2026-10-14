"""Rollback forecasts: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.budget.feature_view_budget import (
    FeatureViewBudget,
    feature_view_budget_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollbackForecastStatus(StrEnum):
    """Where a rollback forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackForecast:
    """One rollback forecast, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    retries: int
    priority: int
    status: RollbackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackForecastStatus) -> bool:
        match self.status:
            case RollbackForecastStatus.REQUESTED:
                match next_:
                    case RollbackForecastStatus.REVOKED:
                        return True
                return False
            case RollbackForecastStatus.GRANTED:
                match next_:
                    case RollbackForecastStatus.REVOKED:
                        return True
                return False
            case RollbackForecastStatus.REVOKED:
                match next_:
                    case RollbackForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.priority) * float(self.grace_days), 2)

    def copy(self) -> RollbackForecast:
        return RollbackForecast(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            retries=self.retries,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_forecast(code: str, label: str) -> RollbackForecast:
    """Starts a rollback forecast in status requested."""
    return RollbackForecast(
        code=code,
        label=label,
        grace_days=0,
        retries=0,
        priority=0,
        status=RollbackForecastStatus.REQUESTED,
    )


class RollbackForecastRule(Protocol):
    """A rule a rollback forecast must pass. Check returns its problems, or none."""

    def check(self, item: RollbackForecast) -> list[str]: ...


@dataclass
class RollbackForecastCodePrefixRule:
    prefix: str

    def check(self, item: RollbackForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollbackForecastCodeLengthRule:
    max_length: int

    def check(self, item: RollbackForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackForecastRequiredLabelRule:
    message: str

    def check(self, item: RollbackForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackForecastGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollbackForecast) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RollbackForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollbackForecast) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackForecastPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollbackForecast) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollbackForecastValidator:
    """Runs every rule of a rollback forecast."""

    rules: list[RollbackForecastRule]

    def validate(self, item: RollbackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_forecast_validator() -> RollbackForecastValidator:
    return RollbackForecastValidator(
        rules=[RollbackForecastCodePrefixRule(prefix="ACM"), RollbackForecastCodeLengthRule(max_length=86400), RollbackForecastRequiredLabelRule(message="rollback forecast needs an entry"), RollbackForecastGraceDaysRangeRule(min=3600, max=86400), RollbackForecastRetriesRangeRule(min=64, max=86400), RollbackForecastPriorityRangeRule(min=80, max=1000)],
    )


def normalize_rollback_forecast_code(code: str) -> str:
    """Puts a rollback forecast code in its canonical RF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RF-"):
        return clean
    return f"RF-{clean.replace(' ', '-')}"


def merge_rollback_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rollback_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def rollback_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_feature_view_budgets_for_forecast(items: list[FeatureViewBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_rollback_forecasts_from_budget(items: list[FeatureViewBudget]) -> list[RollbackForecast]:
    out: list[RollbackForecast] = []
    for item in items:
        derived = new_rollback_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_rollback_forecast(item: RollbackForecast) -> float:
    return feature_view_budget_weight(8, True)
