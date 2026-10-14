"""Global dead letter forecasts: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.plan.adaptive_consumer_lag_plan import AdaptiveConsumerLagPlan
from acme_data.domains.streaming.consumer_lag.plan.adaptive_consumer_lag_record import (
    adaptive_consumer_lag_record_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalDeadLetterForecastStatus(StrEnum):
    """Where a global dead letter forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalDeadLetterForecast:
    """One global dead letter forecast, with what the planners need to act on it."""

    code: str
    name: str
    title: str
    limit: int
    external_ref: str
    partition: str
    attempts: int
    dataset_id: str
    status: GlobalDeadLetterForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDeadLetterForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalDeadLetterForecastStatus) -> bool:
        match self.status:
            case GlobalDeadLetterForecastStatus.PLANNED:
                return next_ == GlobalDeadLetterForecastStatus.SCHEDULED or next_ == GlobalDeadLetterForecastStatus.IN_PROGRESS
            case GlobalDeadLetterForecastStatus.SCHEDULED:
                match next_:
                    case GlobalDeadLetterForecastStatus.CANCELLED:
                        return True
                return False
            case GlobalDeadLetterForecastStatus.IN_PROGRESS:
                match next_:
                    case GlobalDeadLetterForecastStatus.COMPLETED | GlobalDeadLetterForecastStatus.CANCELLED:
                        return True
                return False
            case GlobalDeadLetterForecastStatus.COMPLETED:
                match next_:
                    case GlobalDeadLetterForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDeadLetterForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dead letter forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(float(self.limit) + float(self.attempts), 2)

    def copy(self) -> GlobalDeadLetterForecast:
        return GlobalDeadLetterForecast(
            code=self.code,
            name=self.name,
            title=self.title,
            limit=self.limit,
            external_ref=self.external_ref,
            partition=self.partition,
            attempts=self.attempts,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_dead_letter_forecast(code: str, name: str) -> GlobalDeadLetterForecast:
    """Starts a global dead letter forecast in status planned."""
    return GlobalDeadLetterForecast(
        code=code,
        name=name,
        title="",
        limit=0,
        external_ref="",
        partition="",
        attempts=0,
        dataset_id="",
        status=GlobalDeadLetterForecastStatus.PLANNED,
    )


class GlobalDeadLetterForecastRule(Protocol):
    """A rule a global dead letter forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDeadLetterForecast) -> list[str]: ...


@dataclass
class GlobalDeadLetterForecastRequiredExternalRefRule:
    message: str

    def check(self, item: GlobalDeadLetterForecast) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterForecastTitleLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterForecastRequiredCodeRule:
    message: str

    def check(self, item: GlobalDeadLetterForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDeadLetterForecastCodeLengthRule:
    max_length: int

    def check(self, item: GlobalDeadLetterForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalDeadLetterForecastValidator:
    """Runs every rule of a global dead letter forecast."""

    rules: list[GlobalDeadLetterForecastRule]

    def validate(self, item: GlobalDeadLetterForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalDeadLetterForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDeadLetterForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dead_letter_forecast_validator() -> GlobalDeadLetterForecastValidator:
    return GlobalDeadLetterForecastValidator(
        rules=[GlobalDeadLetterForecastRequiredExternalRefRule(message="global dead letter forecast needs this field"), GlobalDeadLetterForecastTitleLengthRule(max_length=16), GlobalDeadLetterForecastRequiredCodeRule(message="global dead letter forecast needs this field"), GlobalDeadLetterForecastCodeLengthRule(max_length=1000)],
    )


@dataclass
class GlobalDeadLetterForecastView:
    """How screens and exports show a global dead letter forecast."""

    code: str
    name_text: str
    title_text: str
    limit: str
    external_ref: str
    partition: str
    attempts: str
    dataset_id_text: str
    status_label: str


def to_global_dead_letter_forecast_view(item: GlobalDeadLetterForecast) -> GlobalDeadLetterForecastView:
    return GlobalDeadLetterForecastView(
        code=item.code,
        name_text=truncate(item.name, 64),
        title_text=item.title,
        limit=str(item.limit),
        external_ref=truncate(item.external_ref, 40),
        partition=truncate(item.partition, 80),
        attempts=str(item.attempts),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_dead_letter_forecast_views(
    items: list[GlobalDeadLetterForecast],
) -> list[GlobalDeadLetterForecastView]:
    views: list[GlobalDeadLetterForecastView] = []
    for item in items:
        views.append(to_global_dead_letter_forecast_view(item))
    return views


def sum_global_dead_letter_forecast_view(view: GlobalDeadLetterForecastView) -> float:
    parsed_limit = int(view.limit)
    parsed_attempts = int(view.attempts)
    return float(parsed_limit) + float(parsed_attempts)


@dataclass
class GlobalDeadLetterForecastReport:
    """Totals of global dead letter forecasts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_dead_letter_forecast_report(
    title: str,
    items: list[GlobalDeadLetterForecast],
    clock: Clock,
) -> GlobalDeadLetterForecastReport:
    groups: dict[str, list[GlobalDeadLetterForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalDeadLetterForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return GlobalDeadLetterForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_dead_letter_forecast(score: float) -> str:
    """Names the band a global dead letter forecast score falls in."""
    if score < 24.4:
        return "elevated"
    if score < 44.7:
        return "minimal"
    if score < 61.5:
        return "high"
    return "low"


def global_dead_letter_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51887.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51887.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_dead_letter_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-dead-letter-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_consumer_lag_plans_for_forecast(items: list[AdaptiveConsumerLagPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_global_dead_letter_forecasts_from_plan(
    items: list[AdaptiveConsumerLagPlan],
) -> list[GlobalDeadLetterForecast]:
    out: list[GlobalDeadLetterForecast] = []
    for item in items:
        derived = new_global_dead_letter_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_global_dead_letter_forecast_extra(item: GlobalDeadLetterForecast) -> float:
    return adaptive_consumer_lag_record_weight(7, True)
