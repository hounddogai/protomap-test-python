"""Schema forecasts: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.review.topic_estimate import TopicEstimate
from acme_data.domains.streaming.topic.review.topic_review import normalize_topic_review_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaForecastStatus(StrEnum):
    """Where a schema forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaForecast:
    """The record of a schema forecast and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    minimum: float
    score: float
    limit: int
    attempts: int
    segment: str
    locale: str
    status: SchemaForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaForecastStatus) -> bool:
        match self.status:
            case SchemaForecastStatus.CREATED:
                return next_ == SchemaForecastStatus.VALIDATED or next_ == SchemaForecastStatus.RETIRED
            case SchemaForecastStatus.VALIDATED:
                match next_:
                    case SchemaForecastStatus.PUBLISHED | SchemaForecastStatus.RETIRED:
                        return True
                return False
            case SchemaForecastStatus.PUBLISHED:
                match next_:
                    case SchemaForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema forecast'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_value(self) -> float:
        return round(self.minimum * float(self.limit), 2)

    def copy(self) -> SchemaForecast:
        return SchemaForecast(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            minimum=self.minimum,
            score=self.score,
            limit=self.limit,
            attempts=self.attempts,
            segment=self.segment,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schema_forecast(code: str, label: str) -> SchemaForecast:
    """Starts a schema forecast in status created."""
    return SchemaForecast(
        code=code,
        label=label,
        attributes={},
        minimum=0.0,
        score=0.0,
        limit=0,
        attempts=0,
        segment="",
        locale="",
        status=SchemaForecastStatus.CREATED,
    )


class SchemaForecastRule(Protocol):
    """A rule a schema forecast must pass. Check returns its problems, or none."""

    def check(self, item: SchemaForecast) -> list[str]: ...


@dataclass
class SchemaForecastAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SchemaForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class SchemaForecastCodeLengthRule:
    max_length: int

    def check(self, item: SchemaForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaForecastLimitRangeRule:
    min: int
    max: int

    def check(self, item: SchemaForecast) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaForecastValidator:
    """Runs every rule of a schema forecast."""

    rules: list[SchemaForecastRule]

    def validate(self, item: SchemaForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_forecast_validator() -> SchemaForecastValidator:
    return SchemaForecastValidator(
        rules=[SchemaForecastAllowedLabelRule(allowed=["fallback", "batched"]), SchemaForecastCodeLengthRule(max_length=16), SchemaForecastLimitRangeRule(min=80, max=120)],
    )


class SchemaForecastStep(Protocol):
    """One step of the schema forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaForecast, value: float) -> float: ...


@dataclass
class FlaggedSchemaForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentSchemaForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SchemaForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSchemaForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSchemaForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaForecastEngine:
    """Runs the schema forecast steps in order and keeps a trace of each."""

    steps: list[SchemaForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SchemaForecast) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[SchemaForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schema_forecast_engine(flags: Registry) -> SchemaForecastEngine:
    return SchemaForecastEngine(
        steps=[FlaggedSchemaForecastAdjuster(flags=flags, flag="schema-forecast-manual", percent=5.0), MinimumSchemaForecastAdjuster(minimum=1.9), SegmentSchemaForecastAdjuster(factors={"retail": 0.87}), CapSchemaForecastAdjuster(cap=43517.0), RoundingSchemaForecastAdjuster(step=1.0)],
        trace=[],
        floor=1.9,
        ceiling=75129.7,
    )


@dataclass
class SchemaForecastReport:
    """Totals of schema forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_schema_forecast_report(title: str, items: list[SchemaForecast], clock: Clock) -> SchemaForecastReport:
    groups: dict[str, list[SchemaForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return SchemaForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_schema_forecast(score: float) -> str:
    """Names the band a schema forecast score falls in."""
    if score < 21.5:
        return "medium"
    if score < 31.8:
        return "ok"
    if score < 36.2:
        return "minimal"
    if score < 76.5:
        return "critical"
    return "watch"


def schema_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_topic_estimates_for_forecast(items: list[TopicEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_schema_forecasts_from_estimate(items: list[TopicEstimate]) -> list[SchemaForecast]:
    out: list[SchemaForecast] = []
    for item in items:
        derived = new_schema_forecast(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_schema_forecast(item: SchemaForecast) -> str:
    return normalize_topic_review_code(item.code)
