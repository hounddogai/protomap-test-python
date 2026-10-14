"""Topic records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TopicRecordStatus(StrEnum):
    """Where a topic record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TopicRecord:
    """One topic record, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    limit: int
    currency: str
    visible: bool
    batch_size: int
    expires_at: int
    unit: str
    status: TopicRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TopicRecordStatus) -> bool:
        match self.status:
            case TopicRecordStatus.DRAFT:
                return next_ == TopicRecordStatus.PENDING or next_ == TopicRecordStatus.ACTIVE
            case TopicRecordStatus.PENDING:
                return next_ == TopicRecordStatus.SUSPENDED
            case TopicRecordStatus.ACTIVE:
                return next_ == TopicRecordStatus.SUSPENDED or next_ == TopicRecordStatus.CLOSED
            case TopicRecordStatus.SUSPENDED:
                match next_:
                    case TopicRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.watermark) - float(self.expires_at), 2)

    def copy(self) -> TopicRecord:
        return TopicRecord(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            limit=self.limit,
            currency=self.currency,
            visible=self.visible,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_topic_record(code: str, name: str) -> TopicRecord:
    """Starts a topic record in status draft."""
    return TopicRecord(
        code=code,
        name=name,
        watermark=0,
        limit=0,
        currency="",
        visible=False,
        batch_size=0,
        expires_at=0,
        unit="",
        status=TopicRecordStatus.DRAFT,
    )


class TopicRecordRule(Protocol):
    """A rule a topic record must pass. Check returns its problems, or none."""

    def check(self, item: TopicRecord) -> list[str]: ...


@dataclass
class TopicRecordWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TopicRecord) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicRecordRequiredNameRule:
    message: str

    def check(self, item: TopicRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicRecordRequiredCurrencyRule:
    message: str

    def check(self, item: TopicRecord) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicRecordValidator:
    """Runs every rule of a topic record."""

    rules: list[TopicRecordRule]

    def validate(self, item: TopicRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_record_validator() -> TopicRecordValidator:
    return TopicRecordValidator(
        rules=[TopicRecordWatermarkRangeRule(min=16, max=86400), TopicRecordRequiredNameRule(message="topic record needs an entry"), TopicRecordRequiredCurrencyRule(message="topic record needs an entry")],
    )


class TopicRecordAdjuster(Protocol):
    """One step of the topic record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicRecord, value: float) -> float: ...


@dataclass
class PercentTopicRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTopicRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTopicRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitTopicRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TopicRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTopicRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TopicRecordLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: TopicRecord, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TopicRecordEngine:
    """Runs the topic record steps in order and keeps a trace of each."""

    steps: list[TopicRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicRecord) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[TopicRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_record_engine(flags: Registry) -> TopicRecordEngine:
    return TopicRecordEngine(
        steps=[PercentTopicRecordAdjuster(percent=-4.0), MinimumTopicRecordAdjuster(minimum=38.5), FlaggedTopicRecordAdjuster(flags=flags, flag="topic-record-rolling", percent=5.3), UnitTopicRecordAdjuster(factors={"retail": 0.87}), RoundingTopicRecordAdjuster(step=0.1), TopicRecordLimitOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=2.8,
        ceiling=44331.6,
    )


def topic_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39227.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39227.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_topic_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_topic_record(score: float) -> str:
    """Names the band a topic record score falls in."""
    if score < 26.5:
        return "medium"
    if score < 28.5:
        return "minimal"
    if score < 36.4:
        return "critical"
    if score < 50.8:
        return "high"
    return "watch"
