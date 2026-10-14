"""Tiered schema budgets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredSchemaBudgetStatus(StrEnum):
    """Where a tiered schema budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredSchemaBudget:
    """The record of a tiered schema budget and its current status."""

    code: str
    name: str
    country: str
    unit: str
    window_days: int
    visible: bool
    title: str
    owner_team: str
    channel: str
    margin: float
    segment: str
    status: TieredSchemaBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaBudgetStatus) -> bool:
        match self.status:
            case TieredSchemaBudgetStatus.REQUESTED:
                match next_:
                    case TieredSchemaBudgetStatus.GRANTED | TieredSchemaBudgetStatus.REVOKED:
                        return True
                return False
            case TieredSchemaBudgetStatus.GRANTED:
                match next_:
                    case TieredSchemaBudgetStatus.EXPIRED:
                        return True
                return False
            case TieredSchemaBudgetStatus.REVOKED:
                match next_:
                    case TieredSchemaBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSchemaBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) + self.margin, 2)

    def copy(self) -> TieredSchemaBudget:
        return TieredSchemaBudget(
            code=self.code,
            name=self.name,
            country=self.country,
            unit=self.unit,
            window_days=self.window_days,
            visible=self.visible,
            title=self.title,
            owner_team=self.owner_team,
            channel=self.channel,
            margin=self.margin,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_schema_budget(code: str, name: str) -> TieredSchemaBudget:
    """Starts a tiered schema budget in status requested."""
    return TieredSchemaBudget(
        code=code,
        name=name,
        country="",
        unit="",
        window_days=0,
        visible=False,
        title="",
        owner_team="",
        channel="",
        margin=0.0,
        segment="",
        status=TieredSchemaBudgetStatus.REQUESTED,
    )


class TieredSchemaBudgetRule(Protocol):
    """A rule a tiered schema budget must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaBudget) -> list[str]: ...


@dataclass
class TieredSchemaBudgetUnitLengthRule:
    max_length: int

    def check(self, item: TieredSchemaBudget) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaBudgetMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredSchemaBudget) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaBudgetAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: TieredSchemaBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is not allowed"]
        return []


@dataclass
class TieredSchemaBudgetValidator:
    """Runs every rule of a tiered schema budget."""

    rules: list[TieredSchemaBudgetRule]

    def validate(self, item: TieredSchemaBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSchemaBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_budget_validator() -> TieredSchemaBudgetValidator:
    return TieredSchemaBudgetValidator(
        rules=[TieredSchemaBudgetUnitLengthRule(max_length=32), TieredSchemaBudgetMarginRangeRule(min=2.8, max=4244.9), TieredSchemaBudgetAllowedSegmentRule(allowed=["fallback", "manual"])],
    )


class TieredSchemaBudgetAdjuster(Protocol):
    """One step of the tiered schema budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSchemaBudget, value: float) -> float: ...


@dataclass
class MinimumTieredSchemaBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredSchemaBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredSchemaBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSchemaBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredSchemaBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredSchemaBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredSchemaBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredSchemaBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredSchemaBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSchemaBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaBudgetEngine:
    """Runs the tiered schema budget steps in order and keeps a trace of each."""

    steps: list[TieredSchemaBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredSchemaBudget) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredSchemaBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_schema_budget_engine(flags: Registry) -> TieredSchemaBudgetEngine:
    return TieredSchemaBudgetEngine(
        steps=[MinimumTieredSchemaBudgetAdjuster(minimum=8.6), PercentTieredSchemaBudgetAdjuster(percent=-14.5), TieredTieredSchemaBudgetAdjuster(bounds=[343.0, 4902.0, 7807.0], rates=[1.05, 0.84, 1.03]), RoundingTieredSchemaBudgetAdjuster(step=1.0), FlaggedTieredSchemaBudgetAdjuster(flags=flags, flag="tiered-schema-budget-pending", percent=-2.9)],
        trace=[],
        floor=3.2,
        ceiling=39389.7,
    )


@dataclass
class TieredSchemaBudgetView:
    """How screens and exports show a tiered schema budget."""

    code: str
    name: str
    country: str
    unit_text: str
    window_days: str
    visible: str
    title: str
    owner_team: str
    channel_text: str
    margin: str
    segment: str
    status_label: str


def to_tiered_schema_budget_view(item: TieredSchemaBudget) -> TieredSchemaBudgetView:
    return TieredSchemaBudgetView(
        code=truncate(item.code, 80),
        name=item.name,
        country=item.country,
        unit_text=truncate(item.unit, 120),
        window_days=str(item.window_days),
        visible=f"{item.visible}",
        title=item.title,
        owner_team=item.owner_team,
        channel_text=item.channel,
        margin=format(item.margin, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schema_budget_views(items: list[TieredSchemaBudget]) -> list[TieredSchemaBudgetView]:
    views: list[TieredSchemaBudgetView] = []
    for item in items:
        views.append(to_tiered_schema_budget_view(item))
    return views


def sum_tiered_schema_budget_view(view: TieredSchemaBudgetView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_margin = float(view.margin)
    return float(parsed_window_days) + parsed_margin


def classify_tiered_schema_budget(score: float) -> str:
    """Names the band a tiered schema budget score falls in."""
    if score < 22.2:
        return "elevated"
    if score < 60.3:
        return "watch"
    if score < 83.0:
        return "minimal"
    if score < 87.6:
        return "ok"
    return "medium"


def probe_tiered_schema_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-schema-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
