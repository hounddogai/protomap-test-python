"""Primary view forecasts: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryViewForecastStatus(StrEnum):
    """Where a primary view forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryViewForecast:
    """A primary view forecast. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    maximum: float
    source: str
    amount: float
    pinned: bool
    revision: int
    active: bool
    notes: str
    window_days: int
    status: PrimaryViewForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewForecastStatus) -> bool:
        match self.status:
            case PrimaryViewForecastStatus.CREATED:
                return next_ == PrimaryViewForecastStatus.PUBLISHED
            case PrimaryViewForecastStatus.VALIDATED:
                return next_ == PrimaryViewForecastStatus.PUBLISHED or next_ == PrimaryViewForecastStatus.RETIRED
            case PrimaryViewForecastStatus.PUBLISHED:
                match next_:
                    case PrimaryViewForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryViewForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'primary view forecast'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.maximum + float(self.attempts), 2)

    def copy(self) -> PrimaryViewForecast:
        return PrimaryViewForecast(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            maximum=self.maximum,
            source=self.source,
            amount=self.amount,
            pinned=self.pinned,
            revision=self.revision,
            active=self.active,
            notes=self.notes,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_view_forecast(code: str, label: str) -> PrimaryViewForecast:
    """Starts a primary view forecast in status created."""
    return PrimaryViewForecast(
        code=code,
        label=label,
        attempts=0,
        maximum=0.0,
        source="",
        amount=0.0,
        pinned=False,
        revision=0,
        active=False,
        notes="",
        window_days=0,
        status=PrimaryViewForecastStatus.CREATED,
    )


class PrimaryViewForecastAdjuster(Protocol):
    """One step of the primary view forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryViewForecast, value: float) -> float: ...


@dataclass
class PercentPrimaryViewForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimaryViewForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryViewForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryViewForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryViewForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryViewForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryViewForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryViewForecastEngine:
    """Runs the primary view forecast steps in order and keeps a trace of each."""

    steps: list[PrimaryViewForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryViewForecast) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryViewForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_view_forecast_engine(flags: Registry) -> PrimaryViewForecastEngine:
    return PrimaryViewForecastEngine(
        steps=[PercentPrimaryViewForecastAdjuster(percent=22.8), SourcePrimaryViewForecastAdjuster(factors={"retail": 1.04}), FlaggedPrimaryViewForecastAdjuster(flags=flags, flag="primary-view-forecast-global", percent=-7.1), CapPrimaryViewForecastAdjuster(cap=6947.0), RoundingPrimaryViewForecastAdjuster(step=0.05), MinimumPrimaryViewForecastAdjuster(minimum=38.1)],
        trace=[],
        floor=5.0,
        ceiling=19414.5,
    )


@dataclass
class PrimaryViewForecastView:
    """How screens and exports show a primary view forecast."""

    code: str
    label_text: str
    attempts: str
    maximum: str
    source: str
    amount: str
    pinned: str
    revision_text: str
    active_text: str
    notes: str
    window_days: str
    status_label: str


def to_primary_view_forecast_view(item: PrimaryViewForecast) -> PrimaryViewForecastView:
    return PrimaryViewForecastView(
        code=item.code,
        label_text=item.label,
        attempts=str(item.attempts),
        maximum=format(item.maximum, ".2f"),
        source=item.source,
        amount=format(item.amount, ".2f"),
        pinned=f"{item.pinned}",
        revision_text=str(item.revision),
        active_text=f"{item.active}",
        notes=item.notes,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_view_forecast_views(items: list[PrimaryViewForecast]) -> list[PrimaryViewForecastView]:
    views: list[PrimaryViewForecastView] = []
    for item in items:
        views.append(to_primary_view_forecast_view(item))
    return views


def sum_primary_view_forecast_view(view: PrimaryViewForecastView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_maximum = float(view.maximum)
    parsed_amount = float(view.amount)
    return float(parsed_attempts) + parsed_maximum + parsed_amount


def primary_view_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61116.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61116.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_view_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-view-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
