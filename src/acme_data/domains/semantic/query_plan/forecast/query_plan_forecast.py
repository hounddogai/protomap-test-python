"""Query plan forecasts: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanForecastStatus(StrEnum):
    """Where a query plan forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanForecast:
    """The record of a query plan forecast and its current status."""

    code: str
    name: str
    tags: list[str]
    owner_id: str
    freshness_hours: int
    model_id: str
    sequence: int
    accuracy: float
    dataset_id: str
    status: QueryPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanForecastStatus) -> bool:
        match self.status:
            case QueryPlanForecastStatus.IDLE:
                match next_:
                    case QueryPlanForecastStatus.WARMING | QueryPlanForecastStatus.STOPPED:
                        return True
                return False
            case QueryPlanForecastStatus.WARMING:
                return next_ == QueryPlanForecastStatus.READY or next_ == QueryPlanForecastStatus.STOPPED
            case QueryPlanForecastStatus.READY:
                return next_ == QueryPlanForecastStatus.DRAINING
            case QueryPlanForecastStatus.DRAINING:
                match next_:
                    case QueryPlanForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.freshness_hours) - float(self.sequence), 2)

    def copy(self) -> QueryPlanForecast:
        return QueryPlanForecast(
            code=self.code,
            name=self.name,
            tags=self.tags,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            model_id=self.model_id,
            sequence=self.sequence,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_forecast(code: str, name: str) -> QueryPlanForecast:
    """Starts a query plan forecast in status idle."""
    return QueryPlanForecast(
        code=code,
        name=name,
        tags=[],
        owner_id="",
        freshness_hours=0,
        model_id="",
        sequence=0,
        accuracy=0.0,
        dataset_id="",
        status=QueryPlanForecastStatus.IDLE,
    )


class QueryPlanForecastModifier(Protocol):
    """One step of the query plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanForecast, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanForecastAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: QueryPlanForecast, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingQueryPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanForecastEngine:
    """Runs the query plan forecast steps in order and keeps a trace of each."""

    steps: list[QueryPlanForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanForecast) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[QueryPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_forecast_engine(flags: Registry) -> QueryPlanForecastEngine:
    return QueryPlanForecastEngine(
        steps=[FlaggedQueryPlanForecastAdjuster(flags=flags, flag="query-plan-forecast-primary", percent=9.0), QueryPlanForecastAccuracyOffsetAdjuster(weight=1.33), RoundingQueryPlanForecastAdjuster(step=5.0)],
        trace=[],
        floor=0.6,
        ceiling=74301.9,
    )


@dataclass
class QueryPlanForecastView:
    """How screens and exports show a query plan forecast."""

    code_text: str
    name: str
    owner_id: str
    freshness_hours: str
    model_id: str
    sequence: str
    accuracy: str
    dataset_id_text: str
    status_label: str


def to_query_plan_forecast_view(item: QueryPlanForecast) -> QueryPlanForecastView:
    return QueryPlanForecastView(
        code_text=item.code,
        name=truncate(item.name, 80),
        owner_id=item.owner_id,
        freshness_hours=str(item.freshness_hours),
        model_id=item.model_id,
        sequence=str(item.sequence),
        accuracy=format(item.accuracy, ".2f"),
        dataset_id_text=truncate(item.dataset_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_forecast_views(items: list[QueryPlanForecast]) -> list[QueryPlanForecastView]:
    views: list[QueryPlanForecastView] = []
    for item in items:
        views.append(to_query_plan_forecast_view(item))
    return views


def sum_query_plan_forecast_view(view: QueryPlanForecastView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_sequence = int(view.sequence)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_freshness_hours) + float(parsed_sequence) + parsed_accuracy


def merge_query_plan_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_plan_forecast_code(code: str) -> str:
    """Puts a query plan forecast code in its canonical QPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPF-"):
        return clean
    return f"QPF-{clean.replace(' ', '-')}"
