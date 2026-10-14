"""Scheduled topic forecasts: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.record_item.capped_schema_forecast import CappedSchemaForecast
from acme_data.domains.streaming.schema.record_item.primary_schema_score import normalize_primary_schema_score_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledTopicForecastStatus(StrEnum):
    """Where a scheduled topic forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledTopicForecast:
    """The record of a scheduled topic forecast and its current status."""

    code: str
    title: str
    revision: int
    description: str
    reviewer: str
    column: str
    partition: str
    owner_id: str
    discount: float
    status: ScheduledTopicForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTopicForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTopicForecastStatus) -> bool:
        match self.status:
            case ScheduledTopicForecastStatus.DRAFT:
                return next_ == ScheduledTopicForecastStatus.PENDING or next_ == ScheduledTopicForecastStatus.CLOSED
            case ScheduledTopicForecastStatus.PENDING:
                return next_ == ScheduledTopicForecastStatus.ACTIVE or next_ == ScheduledTopicForecastStatus.CLOSED
            case ScheduledTopicForecastStatus.ACTIVE:
                return next_ == ScheduledTopicForecastStatus.SUSPENDED or next_ == ScheduledTopicForecastStatus.CLOSED
            case ScheduledTopicForecastStatus.SUSPENDED:
                match next_:
                    case ScheduledTopicForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTopicForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled topic forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.discount * float(self.revision), 2)

    def copy(self) -> ScheduledTopicForecast:
        return ScheduledTopicForecast(
            code=self.code,
            title=self.title,
            revision=self.revision,
            description=self.description,
            reviewer=self.reviewer,
            column=self.column,
            partition=self.partition,
            owner_id=self.owner_id,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_topic_forecast(code: str, title: str) -> ScheduledTopicForecast:
    """Starts a scheduled topic forecast in status draft."""
    return ScheduledTopicForecast(
        code=code,
        title=title,
        revision=0,
        description="",
        reviewer="",
        column="",
        partition="",
        owner_id="",
        discount=0.0,
        status=ScheduledTopicForecastStatus.DRAFT,
    )


class ScheduledTopicForecastRule(Protocol):
    """A rule a scheduled topic forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTopicForecast) -> list[str]: ...


@dataclass
class ScheduledTopicForecastDescriptionLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicForecast) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicForecastRequiredTitleRule:
    message: str

    def check(self, item: ScheduledTopicForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTopicForecastAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ScheduledTopicForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is unknown"]
        return []


@dataclass
class ScheduledTopicForecastRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTopicForecast) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTopicForecastTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledTopicForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTopicForecastValidator:
    """Runs every rule of a scheduled topic forecast."""

    rules: list[ScheduledTopicForecastRule]

    def validate(self, item: ScheduledTopicForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledTopicForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTopicForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_topic_forecast_validator() -> ScheduledTopicForecastValidator:
    return ScheduledTopicForecastValidator(
        rules=[ScheduledTopicForecastDescriptionLengthRule(max_length=86400), ScheduledTopicForecastRequiredTitleRule(message="scheduled topic forecast needs this field"), ScheduledTopicForecastAllowedOwnerIdRule(allowed=["seasonal"]), ScheduledTopicForecastRevisionRangeRule(min=64, max=86400), ScheduledTopicForecastTitleLengthRule(max_length=86400)],
    )


class ScheduledTopicForecastAdjuster(Protocol):
    """One step of the scheduled topic forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTopicForecast, value: float) -> float: ...


@dataclass
class TieredScheduledTopicForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledTopicForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledTopicForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledTopicForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledTopicForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledTopicForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledTopicForecastEngine:
    """Runs the scheduled topic forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledTopicForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledTopicForecast) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTopicForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_topic_forecast_engine() -> ScheduledTopicForecastEngine:
    return ScheduledTopicForecastEngine(
        steps=[TieredScheduledTopicForecastAdjuster(bounds=[3648.0, 4518.0, 4971.0, 6191.0], rates=[1.04, 1.09, 0.85, 1.06]), RoundingScheduledTopicForecastAdjuster(step=0.5), MinimumScheduledTopicForecastAdjuster(minimum=16.7)],
        trace=[],
        floor=0.1,
        ceiling=92414.7,
    )


@dataclass
class ScheduledTopicForecastReport:
    """Totals of scheduled topic forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_topic_forecast_report(
    title: str,
    items: list[ScheduledTopicForecast],
    clock: Clock,
) -> ScheduledTopicForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledTopicForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_topic_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92161.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92161.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_topic_forecast(score: float) -> str:
    """Names the band a scheduled topic forecast score falls in."""
    if score < 32.9:
        return "low"
    if score < 36.4:
        return "minimal"
    if score < 62.6:
        return "ok"
    if score < 78.7:
        return "watch"
    return "medium"


def normalize_scheduled_topic_forecast_code(code: str) -> str:
    """Puts a scheduled topic forecast code in its canonical STF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STF-"):
        return clean
    return f"STF-{clean.replace(' ', '-')}"


def probe_scheduled_topic_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-topic-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_capped_schema_forecasts_for_forecast(items: list[CappedSchemaForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_scheduled_topic_forecasts_from_forecast(
    items: list[CappedSchemaForecast],
) -> list[ScheduledTopicForecast]:
    out: list[ScheduledTopicForecast] = []
    for item in items:
        derived = new_scheduled_topic_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_scheduled_topic_forecast(item: ScheduledTopicForecast) -> str:
    return normalize_primary_schema_score_code(item.code)
