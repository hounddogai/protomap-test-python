"""Rolling training run forecasts: the record, its calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_ledger.tiered_shadow_ledger import (
    TieredShadowLedger,
    tiered_shadow_ledger_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingTrainingRunForecastStatus(StrEnum):
    """Where a rolling training run forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingTrainingRunForecast:
    """One rolling training run forecast, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    window_days: int
    segment: str
    margin: float
    priority: int
    status: RollingTrainingRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTrainingRunForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingTrainingRunForecastStatus) -> bool:
        match self.status:
            case RollingTrainingRunForecastStatus.PROPOSED:
                return next_ == RollingTrainingRunForecastStatus.REJECTED
            case RollingTrainingRunForecastStatus.APPROVED:
                match next_:
                    case RollingTrainingRunForecastStatus.WITHDRAWN:
                        return True
                return False
            case RollingTrainingRunForecastStatus.REJECTED:
                match next_:
                    case RollingTrainingRunForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTrainingRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling training run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.window_days) + float(self.priority), 2)

    def copy(self) -> RollingTrainingRunForecast:
        return RollingTrainingRunForecast(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            segment=self.segment,
            margin=self.margin,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_training_run_forecast(code: str, title: str) -> RollingTrainingRunForecast:
    """Starts a rolling training run forecast in status proposed."""
    return RollingTrainingRunForecast(
        code=code,
        title=title,
        sample_rate=0.0,
        window_days=0,
        segment="",
        margin=0.0,
        priority=0,
        status=RollingTrainingRunForecastStatus.PROPOSED,
    )


class RollingTrainingRunForecastAdjuster(Protocol):
    """One step of the rolling training run forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTrainingRunForecast, value: float) -> float: ...


@dataclass
class RoundingRollingTrainingRunForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingTrainingRunForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollingTrainingRunForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingTrainingRunForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingTrainingRunForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTrainingRunForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingTrainingRunForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingTrainingRunForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingTrainingRunForecastEngine:
    """Runs the rolling training run forecast steps in order and keeps a trace of each."""

    steps: list[RollingTrainingRunForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingTrainingRunForecast) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RollingTrainingRunForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_training_run_forecast_engine(flags: Registry) -> RollingTrainingRunForecastEngine:
    return RollingTrainingRunForecastEngine(
        steps=[RoundingRollingTrainingRunForecastAdjuster(step=0.1), TieredRollingTrainingRunForecastAdjuster(bounds=[773.0, 4526.0, 6572.0, 7410.0], rates=[1.17, 0.97, 0.89, 1.02]), FlaggedRollingTrainingRunForecastAdjuster(flags=flags, flag="rolling-training-run-forecast-primary", percent=-9.2), PercentRollingTrainingRunForecastAdjuster(percent=-22.3)],
        trace=[],
        floor=1.7,
        ceiling=80242.9,
    )


@dataclass
class RollingTrainingRunForecastView:
    """How screens and exports show a rolling training run forecast."""

    code: str
    title_text: str
    sample_rate: str
    window_days: str
    segment: str
    margin: str
    priority_text: str
    status_label: str


def to_rolling_training_run_forecast_view(item: RollingTrainingRunForecast) -> RollingTrainingRunForecastView:
    return RollingTrainingRunForecastView(
        code=item.code,
        title_text=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        window_days=str(item.window_days),
        segment=item.segment,
        margin=format(item.margin, ".2f"),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_training_run_forecast_views(
    items: list[RollingTrainingRunForecast],
) -> list[RollingTrainingRunForecastView]:
    views: list[RollingTrainingRunForecastView] = []
    for item in items:
        views.append(to_rolling_training_run_forecast_view(item))
    return views


def sum_rolling_training_run_forecast_view(view: RollingTrainingRunForecastView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_window_days = int(view.window_days)
    parsed_margin = float(view.margin)
    return parsed_sample_rate + float(parsed_window_days) + parsed_margin


@dataclass
class RollingTrainingRunForecastReport:
    """Totals of rolling training run forecasts by segment."""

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


def build_rolling_training_run_forecast_report(
    title: str,
    items: list[RollingTrainingRunForecast],
    clock: Clock,
) -> RollingTrainingRunForecastReport:
    groups: dict[str, list[RollingTrainingRunForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingTrainingRunForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RollingTrainingRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_training_run_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-training-run-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_training_run_forecast(score: float) -> str:
    """Names the band a rolling training run forecast score falls in."""
    if score < 13.2:
        return "minimal"
    if score < 26.1:
        return "medium"
    if score < 50.2:
        return "elevated"
    if score < 93.8:
        return "low"
    return "critical"


def summarize_tiered_shadow_ledgers_for_forecast(items: list[TieredShadowLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_training_run_forecasts_from_ledger(
    items: list[TieredShadowLedger],
) -> list[RollingTrainingRunForecast]:
    out: list[RollingTrainingRunForecast] = []
    for item in items:
        derived = new_rolling_training_run_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_rolling_training_run_forecast(item: RollingTrainingRunForecast) -> str:
    return tiered_shadow_ledger_bucket(item.effective_exposure())
