"""Rule set forecasts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetForecastStatus(StrEnum):
    """Where a rule set forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetForecast:
    """One rule set forecast, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    checksum: str
    unit: str
    dataset_id: str
    score: float
    status: RuleSetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetForecastStatus) -> bool:
        match self.status:
            case RuleSetForecastStatus.DRAFT:
                match next_:
                    case RuleSetForecastStatus.PENDING | RuleSetForecastStatus.SUSPENDED:
                        return True
                return False
            case RuleSetForecastStatus.PENDING:
                match next_:
                    case RuleSetForecastStatus.SUSPENDED:
                        return True
                return False
            case RuleSetForecastStatus.ACTIVE:
                return next_ == RuleSetForecastStatus.SUSPENDED
            case RuleSetForecastStatus.SUSPENDED:
                match next_:
                    case RuleSetForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RuleSetForecast:
        return RuleSetForecast(
            code=self.code,
            name=self.name,
            locale=self.locale,
            checksum=self.checksum,
            unit=self.unit,
            dataset_id=self.dataset_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rule_set_forecast(code: str, name: str) -> RuleSetForecast:
    """Starts a rule set forecast in status draft."""
    return RuleSetForecast(
        code=code,
        name=name,
        locale="",
        checksum="",
        unit="",
        dataset_id="",
        score=0.0,
        status=RuleSetForecastStatus.DRAFT,
    )


class RuleSetForecastRule(Protocol):
    """A rule a rule set forecast must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetForecast) -> list[str]: ...


@dataclass
class RuleSetForecastNameLengthRule:
    max_length: int

    def check(self, item: RuleSetForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetForecastChecksumLengthRule:
    max_length: int

    def check(self, item: RuleSetForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetForecastCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetForecastRequiredLocaleRule:
    message: str

    def check(self, item: RuleSetForecast) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetForecastValidator:
    """Runs every rule of a rule set forecast."""

    rules: list[RuleSetForecastRule]

    def validate(self, item: RuleSetForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_forecast_validator() -> RuleSetForecastValidator:
    return RuleSetForecastValidator(
        rules=[RuleSetForecastNameLengthRule(max_length=80), RuleSetForecastChecksumLengthRule(max_length=1000), RuleSetForecastCodeLengthRule(max_length=3600), RuleSetForecastRequiredLocaleRule(message="rule set forecast needs an entry")],
    )


class RuleSetForecastFactor(Protocol):
    """One step of the rule set forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetForecast, value: float) -> float: ...


@dataclass
class PercentRuleSetForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleRuleSetForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RuleSetForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetForecastScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: RuleSetForecast, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumRuleSetForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetForecastEngine:
    """Runs the rule set forecast steps in order and keeps a trace of each."""

    steps: list[RuleSetForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_forecast_engine() -> RuleSetForecastEngine:
    return RuleSetForecastEngine(
        steps=[PercentRuleSetForecastAdjuster(percent=0.9), LocaleRuleSetForecastAdjuster(factors={"west": 1.4, "south": 0.96}), RuleSetForecastScoreOffsetAdjuster(weight=1.74), MinimumRuleSetForecastAdjuster(minimum=7.7), RoundingRuleSetForecastAdjuster(step=0.5)],
        trace=[],
        floor=3.9,
        ceiling=42878.7,
    )


@dataclass
class RuleSetForecastView:
    """How screens and exports show a rule set forecast."""

    code: str
    name: str
    locale: str
    checksum: str
    unit: str
    dataset_id_text: str
    score: str
    status_label: str


def to_rule_set_forecast_view(item: RuleSetForecast) -> RuleSetForecastView:
    return RuleSetForecastView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        locale=item.locale,
        checksum=truncate(item.checksum, 120),
        unit=item.unit,
        dataset_id_text=item.dataset_id,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_forecast_views(items: list[RuleSetForecast]) -> list[RuleSetForecastView]:
    views: list[RuleSetForecastView] = []
    for item in items:
        views.append(to_rule_set_forecast_view(item))
    return views


def sum_rule_set_forecast_view(view: RuleSetForecastView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class RuleSetForecastReport:
    """Totals of rule set forecasts by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_rule_set_forecast_report(title: str, items: list[RuleSetForecast], clock: Clock) -> RuleSetForecastReport:
    groups: dict[str, list[RuleSetForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RuleSetForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rule_set_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_rule_set_forecast_code(code: str) -> str:
    """Puts a rule set forecast code in its canonical RSF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSF-"):
        return clean
    return f"RSF-{clean.replace(' ', '-')}"


def probe_rule_set_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rule_set_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
