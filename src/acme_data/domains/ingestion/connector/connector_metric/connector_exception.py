"""Connector exceptions: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorExceptionStatus(StrEnum):
    """Where a connector exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorException:
    """A connector exception as the connector team keeps it."""

    code: str
    label: str
    timezone: str
    title: str
    approved: bool
    description: str
    attempts: int
    summary: str
    starts_at: int
    status: ConnectorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorExceptionStatus) -> bool:
        match self.status:
            case ConnectorExceptionStatus.NEW:
                match next_:
                    case ConnectorExceptionStatus.RUNNING | ConnectorExceptionStatus.FAILED:
                        return True
                return False
            case ConnectorExceptionStatus.QUEUED:
                return next_ == ConnectorExceptionStatus.RUNNING
            case ConnectorExceptionStatus.RUNNING:
                return next_ == ConnectorExceptionStatus.DONE
            case ConnectorExceptionStatus.DONE:
                return next_ == ConnectorExceptionStatus.FAILED
        return False

    def move_to(self, next_: ConnectorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'connector exception'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.attempts) - float(self.starts_at), 2)

    def copy(self) -> ConnectorException:
        return ConnectorException(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            title=self.title,
            approved=self.approved,
            description=self.description,
            attempts=self.attempts,
            summary=self.summary,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_connector_exception(code: str, label: str) -> ConnectorException:
    """Starts a connector exception in status new."""
    return ConnectorException(
        code=code,
        label=label,
        timezone="",
        title="",
        approved=False,
        description="",
        attempts=0,
        summary="",
        starts_at=0,
        status=ConnectorExceptionStatus.NEW,
    )


class ConnectorExceptionFactor(Protocol):
    """One step of the connector exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorException, value: float) -> float: ...


@dataclass
class LabelConnectorExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConnectorException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumConnectorExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentConnectorExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorExceptionStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ConnectorException, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapConnectorExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedConnectorExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorExceptionEngine:
    """Runs the connector exception steps in order and keeps a trace of each."""

    steps: list[ConnectorExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConnectorException) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_connector_exception_engine(flags: Registry) -> ConnectorExceptionEngine:
    return ConnectorExceptionEngine(
        steps=[LabelConnectorExceptionAdjuster(factors={"north": 0.9, "online": 1.36}), MinimumConnectorExceptionAdjuster(minimum=10.8), PercentConnectorExceptionAdjuster(percent=20.9), ConnectorExceptionStartsAtOffsetAdjuster(weight=0.09), CapConnectorExceptionAdjuster(cap=41923.0), FlaggedConnectorExceptionAdjuster(flags=flags, flag="connector-exception-regional", percent=-2.2)],
        trace=[],
        floor=2.3,
        ceiling=84470.6,
    )


@dataclass
class ConnectorExceptionView:
    """How screens and exports show a connector exception."""

    code: str
    label: str
    timezone: str
    title_text: str
    approved_text: str
    description: str
    attempts: str
    summary: str
    starts_at: str
    status_label: str


def to_connector_exception_view(item: ConnectorException) -> ConnectorExceptionView:
    return ConnectorExceptionView(
        code=item.code,
        label=truncate(item.label, 120),
        timezone=item.timezone,
        title_text=truncate(item.title, 80),
        approved_text=f"{item.approved}",
        description=truncate(item.description, 80),
        attempts=str(item.attempts),
        summary=item.summary,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_connector_exception_views(items: list[ConnectorException]) -> list[ConnectorExceptionView]:
    views: list[ConnectorExceptionView] = []
    for item in items:
        views.append(to_connector_exception_view(item))
    return views


def sum_connector_exception_view(view: ConnectorExceptionView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_attempts) + float(parsed_starts_at)


@dataclass
class ConnectorExceptionReport:
    """Totals of connector exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_connector_exception_report(
    title: str,
    items: list[ConnectorException],
    clock: Clock,
) -> ConnectorExceptionReport:
    groups: dict[str, list[ConnectorException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ConnectorExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_connector_exception(score: float) -> str:
    """Names the band a connector exception score falls in."""
    if score < 12.9:
        return "minimal"
    if score < 28.2:
        return "watch"
    if score < 34.3:
        return "critical"
    if score < 97.4:
        return "ok"
    return "high"


def connector_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97611.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97611.0:
            break
        spent += amount
        accepted += 1
    return accepted
