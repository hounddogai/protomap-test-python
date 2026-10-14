"""Connector metrics: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_cycle.global_throttle_snapshot import (
    global_throttle_snapshot_weight,
)
from acme_data.domains.ingestion.throttle.throttle_cycle.regional_throttle_cycle import RegionalThrottleCycle
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ConnectorMetricStatus(StrEnum):
    """Where a connector metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorMetric:
    """A connector metric as the connector team keeps it."""

    code: str
    name: str
    row_count: int
    bytes_scanned: int
    floor_value: float
    unit: str
    status: ConnectorMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorMetricStatus) -> bool:
        match self.status:
            case ConnectorMetricStatus.NEW:
                match next_:
                    case ConnectorMetricStatus.RUNNING:
                        return True
                return False
            case ConnectorMetricStatus.QUEUED:
                match next_:
                    case ConnectorMetricStatus.RUNNING | ConnectorMetricStatus.DONE:
                        return True
                return False
            case ConnectorMetricStatus.RUNNING:
                return next_ == ConnectorMetricStatus.DONE
            case ConnectorMetricStatus.DONE:
                return next_ == ConnectorMetricStatus.FAILED
        return False

    def move_to(self, next_: ConnectorMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.row_count) * float(self.bytes_scanned), 2)

    def copy(self) -> ConnectorMetric:
        return ConnectorMetric(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_connector_metric(code: str, name: str) -> ConnectorMetric:
    """Starts a connector metric in status new."""
    return ConnectorMetric(
        code=code,
        name=name,
        row_count=0,
        bytes_scanned=0,
        floor_value=0.0,
        unit="",
        status=ConnectorMetricStatus.NEW,
    )


class ConnectorMetricRule(Protocol):
    """A rule a connector metric must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorMetric) -> list[str]: ...


@dataclass
class ConnectorMetricNameLengthRule:
    max_length: int

    def check(self, item: ConnectorMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorMetricUnitLengthRule:
    max_length: int

    def check(self, item: ConnectorMetric) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorMetricRequiredCodeRule:
    message: str

    def check(self, item: ConnectorMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorMetricCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorMetricValidator:
    """Runs every rule of a connector metric."""

    rules: list[ConnectorMetricRule]

    def validate(self, item: ConnectorMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_metric_validator() -> ConnectorMetricValidator:
    return ConnectorMetricValidator(
        rules=[ConnectorMetricNameLengthRule(max_length=3600), ConnectorMetricUnitLengthRule(max_length=16), ConnectorMetricRequiredCodeRule(message="connector metric needs this field"), ConnectorMetricCodePrefixRule(prefix="ACM")],
    )


class ConnectorMetricModifier(Protocol):
    """One step of the connector metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorMetric, value: float) -> float: ...


@dataclass
class FlaggedConnectorMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorMetricFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ConnectorMetric, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class PercentConnectorMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConnectorMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConnectorMetricEngine:
    """Runs the connector metric steps in order and keeps a trace of each."""

    steps: list[ConnectorMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorMetric) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_metric_engine(flags: Registry) -> ConnectorMetricEngine:
    return ConnectorMetricEngine(
        steps=[FlaggedConnectorMetricAdjuster(flags=flags, flag="connector-metric-tiered", percent=-3.4), ConnectorMetricFloorValueOffsetAdjuster(weight=0.38), PercentConnectorMetricAdjuster(percent=15.7), TieredConnectorMetricAdjuster(bounds=[3110.0, 5486.0], rates=[0.83, 0.92])],
        trace=[],
        floor=3.3,
        ceiling=74999.9,
    )


@dataclass
class ConnectorMetricView:
    """How screens and exports show a connector metric."""

    code_text: str
    name: str
    row_count_text: str
    bytes_scanned: str
    floor_value: str
    unit: str
    status_label: str


def to_connector_metric_view(item: ConnectorMetric) -> ConnectorMetricView:
    return ConnectorMetricView(
        code_text=item.code,
        name=item.name,
        row_count_text=str(item.row_count),
        bytes_scanned=str(item.bytes_scanned),
        floor_value=format(item.floor_value, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_connector_metric_views(items: list[ConnectorMetric]) -> list[ConnectorMetricView]:
    views: list[ConnectorMetricView] = []
    for item in items:
        views.append(to_connector_metric_view(item))
    return views


def sum_connector_metric_view(view: ConnectorMetricView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_row_count) + float(parsed_bytes_scanned) + parsed_floor_value


def connector_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def connector_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_throttle_cycles_for_metric(items: list[RegionalThrottleCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_connector_metrics_from_cycle(items: list[RegionalThrottleCycle]) -> list[ConnectorMetric]:
    out: list[ConnectorMetric] = []
    for item in items:
        derived = new_connector_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_connector_metric(item: ConnectorMetric) -> float:
    return global_throttle_snapshot_weight(8, True)
