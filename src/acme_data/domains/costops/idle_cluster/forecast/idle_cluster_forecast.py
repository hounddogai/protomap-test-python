"""Idle cluster forecasts: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.digest.global_budget_proposal import GlobalBudgetProposal
from acme_data.domains.costops.budget.digest.regional_budget_digest import regional_budget_digest_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterForecastStatus(StrEnum):
    """Where a idle cluster forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IdleClusterForecast:
    """One idle cluster forecast, with what the planners need to act on it."""

    code: str
    title: str
    ceiling: float
    approved: bool
    timezone: str
    threshold: float
    ratio: float
    status: IdleClusterForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterForecastStatus) -> bool:
        match self.status:
            case IdleClusterForecastStatus.REQUESTED:
                match next_:
                    case IdleClusterForecastStatus.GRANTED | IdleClusterForecastStatus.EXPIRED:
                        return True
                return False
            case IdleClusterForecastStatus.GRANTED:
                match next_:
                    case IdleClusterForecastStatus.REVOKED | IdleClusterForecastStatus.EXPIRED:
                        return True
                return False
            case IdleClusterForecastStatus.REVOKED:
                match next_:
                    case IdleClusterForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.threshold * self.ceiling, 2)

    def copy(self) -> IdleClusterForecast:
        return IdleClusterForecast(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            approved=self.approved,
            timezone=self.timezone,
            threshold=self.threshold,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_forecast(code: str, title: str) -> IdleClusterForecast:
    """Starts a idle cluster forecast in status requested."""
    return IdleClusterForecast(
        code=code,
        title=title,
        ceiling=0.0,
        approved=False,
        timezone="",
        threshold=0.0,
        ratio=0.0,
        status=IdleClusterForecastStatus.REQUESTED,
    )


class IdleClusterForecastRule(Protocol):
    """A rule a idle cluster forecast must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterForecast) -> list[str]: ...


@dataclass
class IdleClusterForecastCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterForecast) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterForecastRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterForecastValidator:
    """Runs every rule of a idle cluster forecast."""

    rules: list[IdleClusterForecastRule]

    def validate(self, item: IdleClusterForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_forecast_validator() -> IdleClusterForecastValidator:
    return IdleClusterForecastValidator(
        rules=[IdleClusterForecastCodeLengthRule(max_length=80), IdleClusterForecastThresholdRangeRule(min=5.4, max=2521.5), IdleClusterForecastRequiredCodeRule(message="idle cluster forecast needs this field")],
    )


class IdleClusterForecastStep(Protocol):
    """One step of the idle cluster forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterForecast, value: float) -> float: ...


@dataclass
class IdleClusterForecastCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: IdleClusterForecast, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumIdleClusterForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedIdleClusterForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleIdleClusterForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IdleClusterForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterForecastEngine:
    """Runs the idle cluster forecast steps in order and keeps a trace of each."""

    steps: list[IdleClusterForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterForecast) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_forecast_engine(flags: Registry) -> IdleClusterForecastEngine:
    return IdleClusterForecastEngine(
        steps=[IdleClusterForecastCeilingOffsetAdjuster(weight=1.22), MinimumIdleClusterForecastAdjuster(minimum=20.1), FlaggedIdleClusterForecastAdjuster(flags=flags, flag="idle-cluster-forecast-scheduled", percent=-3.7), TitleIdleClusterForecastAdjuster(factors={"north": 1.19})],
        trace=[],
        floor=3.5,
        ceiling=97687.3,
    )


@dataclass
class IdleClusterForecastView:
    """How screens and exports show a idle cluster forecast."""

    code: str
    title: str
    ceiling: str
    approved: str
    timezone: str
    threshold: str
    ratio: str
    status_label: str


def to_idle_cluster_forecast_view(item: IdleClusterForecast) -> IdleClusterForecastView:
    return IdleClusterForecastView(
        code=truncate(item.code, 120),
        title=item.title,
        ceiling=format(item.ceiling, ".2f"),
        approved=f"{item.approved}",
        timezone=item.timezone,
        threshold=format(item.threshold, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_forecast_views(items: list[IdleClusterForecast]) -> list[IdleClusterForecastView]:
    views: list[IdleClusterForecastView] = []
    for item in items:
        views.append(to_idle_cluster_forecast_view(item))
    return views


def sum_idle_cluster_forecast_view(view: IdleClusterForecastView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_threshold = float(view.threshold)
    parsed_ratio = float(view.ratio)
    return parsed_ceiling + parsed_threshold + parsed_ratio


@dataclass
class IdleClusterForecastReport:
    """Totals of idle cluster forecasts by title."""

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


def build_idle_cluster_forecast_report(
    title: str,
    items: list[IdleClusterForecast],
    clock: Clock,
) -> IdleClusterForecastReport:
    groups: dict[str, list[IdleClusterForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return IdleClusterForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def idle_cluster_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_idle_cluster_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_budget_proposals_for_forecast(items: list[GlobalBudgetProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_idle_cluster_forecasts_from_proposal(items: list[GlobalBudgetProposal]) -> list[IdleClusterForecast]:
    out: list[IdleClusterForecast] = []
    for item in items:
        derived = new_idle_cluster_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_idle_cluster_forecast(item: IdleClusterForecast) -> str:
    return regional_budget_digest_bucket(item.effective_total())
