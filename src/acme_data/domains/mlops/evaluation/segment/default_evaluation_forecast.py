"""Default evaluation forecasts: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultEvaluationForecastStatus(StrEnum):
    """Where a default evaluation forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultEvaluationForecast:
    """The record of a default evaluation forecast and its current status."""

    code: str
    name: str
    owner_team: str
    quantity: int
    label: str
    attributes: dict[str, str]
    status: DefaultEvaluationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultEvaluationForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultEvaluationForecastStatus) -> bool:
        match self.status:
            case DefaultEvaluationForecastStatus.DRAFT:
                match next_:
                    case DefaultEvaluationForecastStatus.SUSPENDED | DefaultEvaluationForecastStatus.CLOSED:
                        return True
                return False
            case DefaultEvaluationForecastStatus.PENDING:
                return next_ == DefaultEvaluationForecastStatus.SUSPENDED
            case DefaultEvaluationForecastStatus.ACTIVE:
                return next_ == DefaultEvaluationForecastStatus.SUSPENDED or next_ == DefaultEvaluationForecastStatus.CLOSED
            case DefaultEvaluationForecastStatus.SUSPENDED:
                match next_:
                    case DefaultEvaluationForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultEvaluationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default evaluation forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default evaluation forecast'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> DefaultEvaluationForecast:
        return DefaultEvaluationForecast(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            quantity=self.quantity,
            label=self.label,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_evaluation_forecast(code: str, name: str) -> DefaultEvaluationForecast:
    """Starts a default evaluation forecast in status draft."""
    return DefaultEvaluationForecast(
        code=code,
        name=name,
        owner_team="",
        quantity=0,
        label="",
        attributes={},
        status=DefaultEvaluationForecastStatus.DRAFT,
    )


class DefaultEvaluationForecastRule(Protocol):
    """A rule a default evaluation forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultEvaluationForecast) -> list[str]: ...


@dataclass
class DefaultEvaluationForecastRequiredCodeRule:
    message: str

    def check(self, item: DefaultEvaluationForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationForecastRequiredNameRule:
    message: str

    def check(self, item: DefaultEvaluationForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationForecastCodeLengthRule:
    max_length: int

    def check(self, item: DefaultEvaluationForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultEvaluationForecastRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultEvaluationForecast) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationForecastRequiredLabelRule:
    message: str

    def check(self, item: DefaultEvaluationForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultEvaluationForecastValidator:
    """Runs every rule of a default evaluation forecast."""

    rules: list[DefaultEvaluationForecastRule]

    def validate(self, item: DefaultEvaluationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultEvaluationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultEvaluationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_evaluation_forecast_validator() -> DefaultEvaluationForecastValidator:
    return DefaultEvaluationForecastValidator(
        rules=[DefaultEvaluationForecastRequiredCodeRule(message="default evaluation forecast needs a value"), DefaultEvaluationForecastRequiredNameRule(message="default evaluation forecast needs an entry"), DefaultEvaluationForecastCodeLengthRule(max_length=3600), DefaultEvaluationForecastRequiredOwnerTeamRule(message="default evaluation forecast needs a value"), DefaultEvaluationForecastRequiredLabelRule(message="default evaluation forecast needs an entry")],
    )


class DefaultEvaluationForecastFactor(Protocol):
    """One step of the default evaluation forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultEvaluationForecast, value: float) -> float: ...


@dataclass
class OwnerTeamDefaultEvaluationForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultEvaluationForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultEvaluationForecastQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: DefaultEvaluationForecast, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingDefaultEvaluationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultEvaluationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultEvaluationForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultEvaluationForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultEvaluationForecastEngine:
    """Runs the default evaluation forecast steps in order and keeps a trace of each."""

    steps: list[DefaultEvaluationForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultEvaluationForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultEvaluationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_evaluation_forecast_engine() -> DefaultEvaluationForecastEngine:
    return DefaultEvaluationForecastEngine(
        steps=[OwnerTeamDefaultEvaluationForecastAdjuster(factors={"west": 1.06, "east": 0.95, "central": 1.06}), DefaultEvaluationForecastQuantityOffsetAdjuster(weight=0.77), RoundingDefaultEvaluationForecastAdjuster(step=0.1), PercentDefaultEvaluationForecastAdjuster(percent=14.1)],
        trace=[],
        floor=4.2,
        ceiling=52563.9,
    )


@dataclass
class DefaultEvaluationForecastReport:
    """Totals of default evaluation forecasts by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_default_evaluation_forecast_report(
    title: str,
    items: list[DefaultEvaluationForecast],
    clock: Clock,
) -> DefaultEvaluationForecastReport:
    groups: dict[str, list[DefaultEvaluationForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultEvaluationForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultEvaluationForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_evaluation_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_evaluation_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_evaluation_forecast_code(code: str) -> str:
    """Puts a default evaluation forecast code in its canonical DEF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DEF-"):
        return clean
    return f"DEF-{clean.replace(' ', '-')}"
