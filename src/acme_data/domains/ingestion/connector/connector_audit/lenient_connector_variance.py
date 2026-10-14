"""Lenient connector variances: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientConnectorVarianceStatus(StrEnum):
    """Where a lenient connector variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientConnectorVariance:
    """One lenient connector variance, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    starts_at: int
    channel: str
    status: LenientConnectorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorVarianceStatus) -> bool:
        match self.status:
            case LenientConnectorVarianceStatus.PLANNED:
                match next_:
                    case LenientConnectorVarianceStatus.IN_PROGRESS | LenientConnectorVarianceStatus.CANCELLED:
                        return True
                return False
            case LenientConnectorVarianceStatus.SCHEDULED:
                return next_ == LenientConnectorVarianceStatus.IN_PROGRESS or next_ == LenientConnectorVarianceStatus.COMPLETED
            case LenientConnectorVarianceStatus.IN_PROGRESS:
                return next_ == LenientConnectorVarianceStatus.CANCELLED
            case LenientConnectorVarianceStatus.COMPLETED:
                match next_:
                    case LenientConnectorVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientConnectorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> LenientConnectorVariance:
        return LenientConnectorVariance(
            code=self.code,
            name=self.name,
            column=self.column,
            starts_at=self.starts_at,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_connector_variance(code: str, name: str) -> LenientConnectorVariance:
    """Starts a lenient connector variance in status planned."""
    return LenientConnectorVariance(
        code=code,
        name=name,
        column="",
        starts_at=0,
        channel="",
        status=LenientConnectorVarianceStatus.PLANNED,
    )


class LenientConnectorVarianceRule(Protocol):
    """A rule a lenient connector variance must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorVariance) -> list[str]: ...


@dataclass
class LenientConnectorVarianceChannelLengthRule:
    max_length: int

    def check(self, item: LenientConnectorVariance) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConnectorVarianceNameLengthRule:
    max_length: int

    def check(self, item: LenientConnectorVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConnectorVarianceRequiredChannelRule:
    message: str

    def check(self, item: LenientConnectorVariance) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorVarianceRequiredColumnRule:
    message: str

    def check(self, item: LenientConnectorVariance) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorVarianceValidator:
    """Runs every rule of a lenient connector variance."""

    rules: list[LenientConnectorVarianceRule]

    def validate(self, item: LenientConnectorVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConnectorVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_variance_validator() -> LenientConnectorVarianceValidator:
    return LenientConnectorVarianceValidator(
        rules=[LenientConnectorVarianceChannelLengthRule(max_length=1000), LenientConnectorVarianceNameLengthRule(max_length=32), LenientConnectorVarianceRequiredChannelRule(message="lenient connector variance needs this field"), LenientConnectorVarianceRequiredColumnRule(message="lenient connector variance needs a value")],
    )


class LenientConnectorVarianceFactor(Protocol):
    """One step of the lenient connector variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConnectorVariance, value: float) -> float: ...


@dataclass
class ChannelLenientConnectorVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientConnectorVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientConnectorVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientConnectorVarianceStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumLenientConnectorVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientConnectorVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientConnectorVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientConnectorVarianceEngine:
    """Runs the lenient connector variance steps in order and keeps a trace of each."""

    steps: list[LenientConnectorVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientConnectorVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConnectorVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_connector_variance_engine() -> LenientConnectorVarianceEngine:
    return LenientConnectorVarianceEngine(
        steps=[ChannelLenientConnectorVarianceAdjuster(factors={"east": 1.16}), CapLenientConnectorVarianceAdjuster(cap=16721.0), PercentLenientConnectorVarianceAdjuster(percent=-20.7), LenientConnectorVarianceStartsAtOffsetAdjuster(weight=0.44), MinimumLenientConnectorVarianceAdjuster(minimum=31.8), TieredLenientConnectorVarianceAdjuster(bounds=[6404.0, 6707.0, 9784.0], rates=[1.06, 1.09, 1.19])],
        trace=[],
        floor=0.4,
        ceiling=58895.6,
    )


@dataclass
class LenientConnectorVarianceReport:
    """Totals of lenient connector variances by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_lenient_connector_variance_report(
    title: str,
    items: list[LenientConnectorVariance],
    clock: Clock,
) -> LenientConnectorVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientConnectorVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_connector_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_connector_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55395.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55395.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_connector_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_connector_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-connector-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
