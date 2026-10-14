"""Metric windows: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricWindowStatus(StrEnum):
    """Where a metric window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricWindow:
    """The record of a metric window and its current status."""

    code: str
    title: str
    row_count: int
    cost: float
    sample_rate: float
    owner_id: str
    expires_at: int
    status: MetricWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricWindowStatus) -> bool:
        match self.status:
            case MetricWindowStatus.CREATED:
                return next_ == MetricWindowStatus.VALIDATED or next_ == MetricWindowStatus.RETIRED
            case MetricWindowStatus.VALIDATED:
                match next_:
                    case MetricWindowStatus.PUBLISHED | MetricWindowStatus.RETIRED:
                        return True
                return False
            case MetricWindowStatus.PUBLISHED:
                match next_:
                    case MetricWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'metric window'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) - float(self.row_count), 2)

    def copy(self) -> MetricWindow:
        return MetricWindow(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            cost=self.cost,
            sample_rate=self.sample_rate,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_window(code: str, title: str) -> MetricWindow:
    """Starts a metric window in status created."""
    return MetricWindow(
        code=code,
        title=title,
        row_count=0,
        cost=0.0,
        sample_rate=0.0,
        owner_id="",
        expires_at=0,
        status=MetricWindowStatus.CREATED,
    )


class MetricWindowRule(Protocol):
    """A rule a metric window must pass. Check returns its problems, or none."""

    def check(self, item: MetricWindow) -> list[str]: ...


@dataclass
class MetricWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: MetricWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricWindowCostRangeRule:
    min: float
    max: float

    def check(self, item: MetricWindow) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricWindowOwnerIdLengthRule:
    max_length: int

    def check(self, item: MetricWindow) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricWindowRequiredTitleRule:
    message: str

    def check(self, item: MetricWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricWindowValidator:
    """Runs every rule of a metric window."""

    rules: list[MetricWindowRule]

    def validate(self, item: MetricWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_window_validator() -> MetricWindowValidator:
    return MetricWindowValidator(
        rules=[MetricWindowRequiredOwnerIdRule(message="metric window needs a value"), MetricWindowCostRangeRule(min=1.0, max=635.2), MetricWindowOwnerIdLengthRule(max_length=1000), MetricWindowRequiredTitleRule(message="metric window needs this field")],
    )


class MetricWindowStep(Protocol):
    """One step of the metric window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricWindow, value: float) -> float: ...


@dataclass
class MetricWindowSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: MetricWindow, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapMetricWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMetricWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricWindowEngine:
    """Runs the metric window steps in order and keeps a trace of each."""

    steps: list[MetricWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricWindow) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_window_engine() -> MetricWindowEngine:
    return MetricWindowEngine(
        steps=[MetricWindowSampleRateOffsetAdjuster(weight=1.81), CapMetricWindowAdjuster(cap=45229.0), PercentMetricWindowAdjuster(percent=7.5)],
        trace=[],
        floor=1.1,
        ceiling=16819.7,
    )


@dataclass
class MetricWindowView:
    """How screens and exports show a metric window."""

    code: str
    title_text: str
    row_count: str
    cost: str
    sample_rate: str
    owner_id: str
    expires_at: str
    status_label: str


def to_metric_window_view(item: MetricWindow) -> MetricWindowView:
    return MetricWindowView(
        code=item.code,
        title_text=item.title,
        row_count=str(item.row_count),
        cost=format(item.cost, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        owner_id=truncate(item.owner_id, 120),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_metric_window_views(items: list[MetricWindow]) -> list[MetricWindowView]:
    views: list[MetricWindowView] = []
    for item in items:
        views.append(to_metric_window_view(item))
    return views


def sum_metric_window_view(view: MetricWindowView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_cost = float(view.cost)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_row_count) + parsed_cost + parsed_sample_rate


def probe_metric_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def metric_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
