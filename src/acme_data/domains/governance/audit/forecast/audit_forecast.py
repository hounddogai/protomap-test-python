"""Audit forecasts: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditForecastStatus(StrEnum):
    """Where a audit forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AuditForecast:
    """The record of a audit forecast and its current status."""

    code: str
    name: str
    column: str
    partition: str
    grace_days: int
    status: AuditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AuditForecastStatus) -> bool:
        match self.status:
            case AuditForecastStatus.OPEN:
                match next_:
                    case AuditForecastStatus.RESOLVED:
                        return True
                return False
            case AuditForecastStatus.IN_REVIEW:
                match next_:
                    case AuditForecastStatus.RESOLVED:
                        return True
                return False
            case AuditForecastStatus.RESOLVED:
                return next_ == AuditForecastStatus.REOPENED
            case AuditForecastStatus.REOPENED:
                return next_ == AuditForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: AuditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'audit forecast'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> AuditForecast:
        return AuditForecast(
            code=self.code,
            name=self.name,
            column=self.column,
            partition=self.partition,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_forecast(code: str, name: str) -> AuditForecast:
    """Starts a audit forecast in status open."""
    return AuditForecast(
        code=code,
        name=name,
        column="",
        partition="",
        grace_days=0,
        status=AuditForecastStatus.OPEN,
    )


class AuditForecastRule(Protocol):
    """A rule a audit forecast must pass. Check returns its problems, or none."""

    def check(self, item: AuditForecast) -> list[str]: ...


@dataclass
class AuditForecastCodeLengthRule:
    max_length: int

    def check(self, item: AuditForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditForecastRequiredColumnRule:
    message: str

    def check(self, item: AuditForecast) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditForecastGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AuditForecast) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditForecastAllowedColumnRule:
    allowed: list[str]

    def check(self, item: AuditForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is blocked"]
        return []


@dataclass
class AuditForecastValidator:
    """Runs every rule of a audit forecast."""

    rules: list[AuditForecastRule]

    def validate(self, item: AuditForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_forecast_validator() -> AuditForecastValidator:
    return AuditForecastValidator(
        rules=[AuditForecastCodeLengthRule(max_length=64), AuditForecastRequiredColumnRule(message="audit forecast needs a value"), AuditForecastGraceDaysRangeRule(min=1000, max=1000), AuditForecastAllowedColumnRule(allowed=["default"])],
    )


class AuditForecastFactor(Protocol):
    """One step of the audit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditForecast, value: float) -> float: ...


@dataclass
class NameAuditForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AuditForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAuditForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AuditForecastEngine:
    """Runs the audit forecast steps in order and keeps a trace of each."""

    steps: list[AuditForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AuditForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_audit_forecast_engine(flags: Registry) -> AuditForecastEngine:
    return AuditForecastEngine(
        steps=[NameAuditForecastAdjuster(factors={"north": 0.96}), FlaggedAuditForecastAdjuster(flags=flags, flag="audit-forecast-seasonal", percent=8.8), RoundingAuditForecastAdjuster(step=0.25)],
        trace=[],
        floor=3.5,
        ceiling=72035.8,
    )


@dataclass
class AuditForecastReport:
    """Totals of audit forecasts by name."""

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


def build_audit_forecast_report(title: str, items: list[AuditForecast], clock: Clock) -> AuditForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AuditForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_audit_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def audit_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
