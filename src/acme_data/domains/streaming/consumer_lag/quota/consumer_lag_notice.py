"""Consumer lag notices: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagNoticeStatus(StrEnum):
    """Where a consumer lag notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagNotice:
    """A consumer lag notice as the consumer lag team keeps it."""

    code: str
    title: str
    ends_at: int
    checksum: str
    description: str
    priority: int
    version: int
    attributes: dict[str, str]
    maximum: float
    model_id: str
    status: ConsumerLagNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagNoticeStatus) -> bool:
        match self.status:
            case ConsumerLagNoticeStatus.NEW:
                match next_:
                    case ConsumerLagNoticeStatus.QUEUED:
                        return True
                return False
            case ConsumerLagNoticeStatus.QUEUED:
                return next_ == ConsumerLagNoticeStatus.DONE
            case ConsumerLagNoticeStatus.RUNNING:
                return next_ == ConsumerLagNoticeStatus.DONE
            case ConsumerLagNoticeStatus.DONE:
                match next_:
                    case ConsumerLagNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.maximum - float(self.ends_at), 2)

    def copy(self) -> ConsumerLagNotice:
        return ConsumerLagNotice(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            checksum=self.checksum,
            description=self.description,
            priority=self.priority,
            version=self.version,
            attributes=self.attributes,
            maximum=self.maximum,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_notice(code: str, title: str) -> ConsumerLagNotice:
    """Starts a consumer lag notice in status new."""
    return ConsumerLagNotice(
        code=code,
        title=title,
        ends_at=0,
        checksum="",
        description="",
        priority=0,
        version=0,
        attributes={},
        maximum=0.0,
        model_id="",
        status=ConsumerLagNoticeStatus.NEW,
    )


class ConsumerLagNoticeRule(Protocol):
    """A rule a consumer lag notice must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagNotice) -> list[str]: ...


@dataclass
class ConsumerLagNoticePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagNotice) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagNoticeRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagNoticeEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagNotice) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagNoticeChecksumLengthRule:
    max_length: int

    def check(self, item: ConsumerLagNotice) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagNoticeValidator:
    """Runs every rule of a consumer lag notice."""

    rules: list[ConsumerLagNoticeRule]

    def validate(self, item: ConsumerLagNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_notice_validator() -> ConsumerLagNoticeValidator:
    return ConsumerLagNoticeValidator(
        rules=[ConsumerLagNoticePriorityRangeRule(min=64, max=3600), ConsumerLagNoticeRequiredTitleRule(message="consumer lag notice needs this field"), ConsumerLagNoticeEndsAtRangeRule(min=16, max=1000), ConsumerLagNoticeChecksumLengthRule(max_length=16)],
    )


class ConsumerLagNoticeAdjuster(Protocol):
    """One step of the consumer lag notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagNotice, value: float) -> float: ...


@dataclass
class MinimumConsumerLagNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConsumerLagNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedConsumerLagNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagNoticeEngine:
    """Runs the consumer lag notice steps in order and keeps a trace of each."""

    steps: list[ConsumerLagNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_notice_engine(flags: Registry) -> ConsumerLagNoticeEngine:
    return ConsumerLagNoticeEngine(
        steps=[MinimumConsumerLagNoticeAdjuster(minimum=19.3), TieredConsumerLagNoticeAdjuster(bounds=[4056.0, 5083.0, 6588.0, 9698.0], rates=[0.88, 1.19, 0.97, 0.86]), FlaggedConsumerLagNoticeAdjuster(flags=flags, flag="consumer-lag-notice-tiered", percent=4.6)],
        trace=[],
        floor=1.0,
        ceiling=83908.3,
    )


@dataclass
class ConsumerLagNoticeReport:
    """Totals of consumer lag notices by title."""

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


def build_consumer_lag_notice_report(
    title: str,
    items: list[ConsumerLagNotice],
    clock: Clock,
) -> ConsumerLagNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_consumer_lag_notice_code(code: str) -> str:
    """Puts a consumer lag notice code in its canonical CLN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLN-"):
        return clean
    return f"CLN-{clean.replace(' ', '-')}"
