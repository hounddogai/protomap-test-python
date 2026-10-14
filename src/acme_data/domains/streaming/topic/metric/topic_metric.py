"""Topic metrics: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicMetricStatus(StrEnum):
    """Where a topic metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TopicMetric:
    """A topic metric. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    attempts: int
    maximum: float
    cost: float
    channel: str
    status: TopicMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TopicMetricStatus) -> bool:
        match self.status:
            case TopicMetricStatus.IDLE:
                match next_:
                    case TopicMetricStatus.READY:
                        return True
                return False
            case TopicMetricStatus.WARMING:
                match next_:
                    case TopicMetricStatus.DRAINING:
                        return True
                return False
            case TopicMetricStatus.READY:
                return next_ == TopicMetricStatus.DRAINING or next_ == TopicMetricStatus.STOPPED
            case TopicMetricStatus.DRAINING:
                return next_ == TopicMetricStatus.STOPPED
        return False

    def move_to(self, next_: TopicMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.attempts) + self.cost, 2)

    def copy(self) -> TopicMetric:
        return TopicMetric(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            attempts=self.attempts,
            maximum=self.maximum,
            cost=self.cost,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_topic_metric(code: str, title: str) -> TopicMetric:
    """Starts a topic metric in status idle."""
    return TopicMetric(
        code=code,
        title=title,
        accuracy=0.0,
        attempts=0,
        maximum=0.0,
        cost=0.0,
        channel="",
        status=TopicMetricStatus.IDLE,
    )


class TopicMetricRule(Protocol):
    """A rule a topic metric must pass. Check returns its problems, or none."""

    def check(self, item: TopicMetric) -> list[str]: ...


@dataclass
class TopicMetricChannelLengthRule:
    max_length: int

    def check(self, item: TopicMetric) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMetricCodeLengthRule:
    max_length: int

    def check(self, item: TopicMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMetricCostRangeRule:
    min: float
    max: float

    def check(self, item: TopicMetric) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicMetricRequiredCodeRule:
    message: str

    def check(self, item: TopicMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicMetricValidator:
    """Runs every rule of a topic metric."""

    rules: list[TopicMetricRule]

    def validate(self, item: TopicMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_metric_validator() -> TopicMetricValidator:
    return TopicMetricValidator(
        rules=[TopicMetricChannelLengthRule(max_length=80), TopicMetricCodeLengthRule(max_length=16), TopicMetricCostRangeRule(min=1.3, max=889.4), TopicMetricRequiredCodeRule(message="topic metric needs this field")],
    )


class TopicMetricStore(Protocol):
    """Keeps topic metrics by code."""

    def find(self, code: str) -> TopicMetric | None: ...

    def save(self, item: TopicMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicMetric]: ...


@dataclass
class MemoryTopicMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicMetric]
    order: list[str]

    def find(self, code: str) -> TopicMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicMetric) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[TopicMetric]:
        out: list[TopicMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_metric_store() -> TopicMetricStore:
    return MemoryTopicMetricStore(items={}, order=[])


@dataclass
class CachedTopicMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicMetricStore
    entries: dict[str, TopicMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicMetric]:
        return self.inner.list()


def new_cached_topic_metric_store(inner: MemoryTopicMetricStore, ttl: int, clock: Clock) -> TopicMetricStore:
    return CachedTopicMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicMetricQuery:
    """Selects topic metrics. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicMetric]) -> list[TopicMetric]:
        matched: list[TopicMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_metrics(store: TopicMetricStore, query: TopicMetricQuery) -> list[TopicMetric]:
    return query.apply(store.list())


class TopicMetricStep(Protocol):
    """One step of the topic metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicMetric, value: float) -> float: ...


@dataclass
class CapTopicMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelTopicMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: TopicMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTopicMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicMetricMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: TopicMetric, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingTopicMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TopicMetricEngine:
    """Runs the topic metric steps in order and keeps a trace of each."""

    steps: list[TopicMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicMetric) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_metric_engine() -> TopicMetricEngine:
    return TopicMetricEngine(
        steps=[CapTopicMetricAdjuster(cap=18194.0), ChannelTopicMetricAdjuster(factors={"central": 1.37}), PercentTopicMetricAdjuster(percent=-5.9), TopicMetricMaximumOffsetAdjuster(weight=0.42), RoundingTopicMetricAdjuster(step=1.0)],
        trace=[],
        floor=2.9,
        ceiling=38875.3,
    )


@dataclass
class TopicMetricReport:
    """Totals of topic metrics by channel."""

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


def build_topic_metric_report(title: str, items: list[TopicMetric], clock: Clock) -> TopicMetricReport:
    groups: dict[str, list[TopicMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return TopicMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TopicMetricManager:
    """Moves topic metrics through their life cycle and keeps a journal of what it did."""

    store: TopicMetricStore
    validator: TopicMetricValidator
    clock: Clock
    journal: list[str]
    engine: TopicMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic metric {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_topic_metric_manager(store: TopicMetricStore, clock: Clock) -> TopicMetricManager:
    return TopicMetricManager(
        store=store,
        validator=default_topic_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_metric_engine(),
    )


def topic_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60590.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60590.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_topic_metric(score: float) -> str:
    """Names the band a topic metric score falls in."""
    if score < 12.7:
        return "high"
    if score < 17.2:
        return "ok"
    return "low"


def topic_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
