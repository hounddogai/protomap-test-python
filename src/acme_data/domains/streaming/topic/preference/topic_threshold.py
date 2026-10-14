"""Topic thresholds: the record, its validation rules, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.review.consumer_lag_allocation import (
    ConsumerLagAllocation,
    consumer_lag_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicThresholdStatus(StrEnum):
    """Where a topic threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TopicThreshold:
    """One topic threshold, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    segment: str
    retries: int
    status: TopicThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TopicThresholdStatus) -> bool:
        match self.status:
            case TopicThresholdStatus.REQUESTED:
                match next_:
                    case TopicThresholdStatus.EXPIRED:
                        return True
                return False
            case TopicThresholdStatus.GRANTED:
                return next_ == TopicThresholdStatus.REVOKED or next_ == TopicThresholdStatus.EXPIRED
            case TopicThresholdStatus.REVOKED:
                return next_ == TopicThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: TopicThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'topic threshold'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.retries) - self.weight, 2)

    def copy(self) -> TopicThreshold:
        return TopicThreshold(
            code=self.code,
            name=self.name,
            weight=self.weight,
            segment=self.segment,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_topic_threshold(code: str, name: str) -> TopicThreshold:
    """Starts a topic threshold in status requested."""
    return TopicThreshold(
        code=code,
        name=name,
        weight=0.0,
        segment="",
        retries=0,
        status=TopicThresholdStatus.REQUESTED,
    )


class TopicThresholdRule(Protocol):
    """A rule a topic threshold must pass. Check returns its problems, or none."""

    def check(self, item: TopicThreshold) -> list[str]: ...


@dataclass
class TopicThresholdWeightRangeRule:
    min: float
    max: float

    def check(self, item: TopicThreshold) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class TopicThresholdRequiredNameRule:
    message: str

    def check(self, item: TopicThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicThresholdRequiredSegmentRule:
    message: str

    def check(self, item: TopicThreshold) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicThresholdValidator:
    """Runs every rule of a topic threshold."""

    rules: list[TopicThresholdRule]

    def validate(self, item: TopicThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_threshold_validator() -> TopicThresholdValidator:
    return TopicThresholdValidator(
        rules=[TopicThresholdWeightRangeRule(min=6.1, max=3333.5), TopicThresholdRequiredNameRule(message="topic threshold needs a value"), TopicThresholdRequiredSegmentRule(message="topic threshold needs an entry")],
    )


class TopicThresholdFactor(Protocol):
    """One step of the topic threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicThreshold, value: float) -> float: ...


@dataclass
class CapTopicThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicThresholdRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: TopicThreshold, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredTopicThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicThresholdEngine:
    """Runs the topic threshold steps in order and keeps a trace of each."""

    steps: list[TopicThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TopicThreshold) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_topic_threshold_engine() -> TopicThresholdEngine:
    return TopicThresholdEngine(
        steps=[CapTopicThresholdAdjuster(cap=29867.0), TopicThresholdRetriesOffsetAdjuster(weight=0.77), TieredTopicThresholdAdjuster(bounds=[1690.0, 3115.0, 8254.0, 9531.0], rates=[0.84, 1.17, 0.97, 1.04])],
        trace=[],
        floor=2.6,
        ceiling=10492.3,
    )


@dataclass
class TopicThresholdReport:
    """Totals of topic thresholds by segment."""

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


def build_topic_threshold_report(title: str, items: list[TopicThreshold], clock: Clock) -> TopicThresholdReport:
    groups: dict[str, list[TopicThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return TopicThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_topic_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_consumer_lag_allocations_for_threshold(items: list[ConsumerLagAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_topic_thresholds_from_allocation(items: list[ConsumerLagAllocation]) -> list[TopicThreshold]:
    out: list[TopicThreshold] = []
    for item in items:
        derived = new_topic_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_topic_threshold(item: TopicThreshold) -> str:
    return consumer_lag_allocation_bucket(item.weighted_value())
