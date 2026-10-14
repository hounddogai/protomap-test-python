"""Connector adjustments: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorAdjustmentStatus(StrEnum):
    """Where a connector adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConnectorAdjustment:
    """A connector adjustment as the connector team keeps it."""

    code: str
    title: str
    rate: float
    attempts: int
    retries: int
    expires_at: int
    pinned: bool
    status: ConnectorAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConnectorAdjustmentStatus) -> bool:
        match self.status:
            case ConnectorAdjustmentStatus.IDLE:
                match next_:
                    case ConnectorAdjustmentStatus.READY | ConnectorAdjustmentStatus.DRAINING:
                        return True
                return False
            case ConnectorAdjustmentStatus.WARMING:
                return next_ == ConnectorAdjustmentStatus.DRAINING
            case ConnectorAdjustmentStatus.READY:
                match next_:
                    case ConnectorAdjustmentStatus.STOPPED:
                        return True
                return False
            case ConnectorAdjustmentStatus.DRAINING:
                return next_ == ConnectorAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: ConnectorAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * float(self.attempts), 2)

    def copy(self) -> ConnectorAdjustment:
        return ConnectorAdjustment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            attempts=self.attempts,
            retries=self.retries,
            expires_at=self.expires_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_adjustment(code: str, title: str) -> ConnectorAdjustment:
    """Starts a connector adjustment in status idle."""
    return ConnectorAdjustment(
        code=code,
        title=title,
        rate=0.0,
        attempts=0,
        retries=0,
        expires_at=0,
        pinned=False,
        status=ConnectorAdjustmentStatus.IDLE,
    )


class ConnectorAdjustmentRule(Protocol):
    """A rule a connector adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorAdjustment) -> list[str]: ...


@dataclass
class ConnectorAdjustmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorAdjustment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ConnectorAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorAdjustmentPinnedGuardRule:
    limit: float

    def check(self, item: ConnectorAdjustment) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ConnectorAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorAdjustmentRequiredTitleRule:
    message: str

    def check(self, item: ConnectorAdjustment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorAdjustmentValidator:
    """Runs every rule of a connector adjustment."""

    rules: list[ConnectorAdjustmentRule]

    def validate(self, item: ConnectorAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_adjustment_validator() -> ConnectorAdjustmentValidator:
    return ConnectorAdjustmentValidator(
        rules=[ConnectorAdjustmentExpiresAtRangeRule(min=3600, max=86400), ConnectorAdjustmentCodePrefixRule(prefix="Q"), ConnectorAdjustmentPinnedGuardRule(limit=8.8), ConnectorAdjustmentCodeLengthRule(max_length=86400), ConnectorAdjustmentRequiredTitleRule(message="connector adjustment needs a value"), ConnectorAdjustmentTitleLengthRule(max_length=80)],
    )


class ConnectorAdjustmentStep(Protocol):
    """One step of the connector adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorAdjustment, value: float) -> float: ...


@dataclass
class FlaggedConnectorAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentConnectorAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorAdjustmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CapConnectorAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConnectorAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorAdjustmentEngine:
    """Runs the connector adjustment steps in order and keeps a trace of each."""

    steps: list[ConnectorAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorAdjustment) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConnectorAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_adjustment_engine(flags: Registry) -> ConnectorAdjustmentEngine:
    return ConnectorAdjustmentEngine(
        steps=[FlaggedConnectorAdjustmentAdjuster(flags=flags, flag="connector-adjustment-weighted", percent=5.7), RoundingConnectorAdjustmentAdjuster(step=0.5), PercentConnectorAdjustmentAdjuster(percent=21.2), ConnectorAdjustmentRetriesOffsetAdjuster(weight=1.36), CapConnectorAdjustmentAdjuster(cap=16697.0), MinimumConnectorAdjustmentAdjuster(minimum=35.9)],
        trace=[],
        floor=2.3,
        ceiling=32058.0,
    )


@dataclass
class ConnectorAdjustmentView:
    """How screens and exports show a connector adjustment."""

    code: str
    title: str
    rate: str
    attempts: str
    retries_text: str
    expires_at: str
    pinned_text: str
    status_label: str


def to_connector_adjustment_view(item: ConnectorAdjustment) -> ConnectorAdjustmentView:
    return ConnectorAdjustmentView(
        code=truncate(item.code, 40),
        title=item.title,
        rate=format(item.rate, ".2f"),
        attempts=str(item.attempts),
        retries_text=str(item.retries),
        expires_at=str(item.expires_at),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_connector_adjustment_views(items: list[ConnectorAdjustment]) -> list[ConnectorAdjustmentView]:
    views: list[ConnectorAdjustmentView] = []
    for item in items:
        views.append(to_connector_adjustment_view(item))
    return views


def sum_connector_adjustment_view(view: ConnectorAdjustmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_attempts = int(view.attempts)
    parsed_retries = int(view.retries_text)
    return parsed_rate + float(parsed_attempts) + float(parsed_retries)


@dataclass
class ConnectorAdjustmentReport:
    """Totals of connector adjustments by title."""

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


def build_connector_adjustment_report(
    title: str,
    items: list[ConnectorAdjustment],
    clock: Clock,
) -> ConnectorAdjustmentReport:
    groups: dict[str, list[ConnectorAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ConnectorAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def connector_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def connector_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98170.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98170.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_connector_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
