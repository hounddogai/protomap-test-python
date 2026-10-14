"""Topic cycles: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicCycleStatus(StrEnum):
    """Where a topic cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicCycle:
    """The record of a topic cycle and its current status."""

    code: str
    name: str
    starts_at: int
    archived: bool
    sample_rate: float
    batch_size: int
    title: str
    schema_version: int
    category: str
    phone: str
    revision: int
    status: TopicCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicCycleStatus) -> bool:
        match self.status:
            case TopicCycleStatus.NEW:
                return next_ == TopicCycleStatus.QUEUED
            case TopicCycleStatus.QUEUED:
                match next_:
                    case TopicCycleStatus.RUNNING | TopicCycleStatus.DONE:
                        return True
                return False
            case TopicCycleStatus.RUNNING:
                match next_:
                    case TopicCycleStatus.DONE | TopicCycleStatus.FAILED:
                        return True
                return False
            case TopicCycleStatus.DONE:
                match next_:
                    case TopicCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.sample_rate * float(self.starts_at), 2)

    def copy(self) -> TopicCycle:
        return TopicCycle(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            archived=self.archived,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            title=self.title,
            schema_version=self.schema_version,
            category=self.category,
            phone=self.phone,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_topic_cycle(code: str, name: str) -> TopicCycle:
    """Starts a topic cycle in status new."""
    return TopicCycle(
        code=code,
        name=name,
        starts_at=0,
        archived=False,
        sample_rate=0.0,
        batch_size=0,
        title="",
        schema_version=0,
        category="",
        phone="",
        revision=0,
        status=TopicCycleStatus.NEW,
    )


class TopicCycleRule(Protocol):
    """A rule a topic cycle must pass. Check returns its problems, or none."""

    def check(self, item: TopicCycle) -> list[str]: ...


@dataclass
class TopicCycleNameLengthRule:
    max_length: int

    def check(self, item: TopicCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicCycleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: TopicCycle) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class TopicCycleRequiredCategoryRule:
    message: str

    def check(self, item: TopicCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TopicCycle) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicCycleValidator:
    """Runs every rule of a topic cycle."""

    rules: list[TopicCycleRule]

    def validate(self, item: TopicCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_cycle_validator() -> TopicCycleValidator:
    return TopicCycleValidator(
        rules=[TopicCycleNameLengthRule(max_length=1000), TopicCycleSchemaVersionRangeRule(min=32, max=3600), TopicCycleRequiredCategoryRule(message="topic cycle needs this field"), TopicCycleSampleRateRangeRule(min=1.1, max=4605.6)],
    )


class TopicCycleStore(Protocol):
    """Keeps topic cycles by code."""

    def find(self, code: str) -> TopicCycle | None: ...

    def save(self, item: TopicCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicCycle]: ...


@dataclass
class MemoryTopicCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicCycle]
    order: list[str]

    def find(self, code: str) -> TopicCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicCycle) -> None:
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

    def list(self) -> list[TopicCycle]:
        out: list[TopicCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_cycle_store() -> TopicCycleStore:
    return MemoryTopicCycleStore(items={}, order=[])


@dataclass
class CachedTopicCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicCycleStore
    entries: dict[str, TopicCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicCycle]:
        return self.inner.list()


def new_cached_topic_cycle_store(inner: MemoryTopicCycleStore, ttl: int, clock: Clock) -> TopicCycleStore:
    return CachedTopicCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicCycleQuery:
    """Selects topic cycles. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicCycle]) -> list[TopicCycle]:
        matched: list[TopicCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_cycles(store: TopicCycleStore, query: TopicCycleQuery) -> list[TopicCycle]:
    return query.apply(store.list())


class TopicCycleAdjuster(Protocol):
    """One step of the topic cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicCycle, value: float) -> float: ...


@dataclass
class PercentTopicCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTopicCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TopicCycleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: TopicCycle, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedTopicCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTopicCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTopicCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicCycleEngine:
    """Runs the topic cycle steps in order and keeps a trace of each."""

    steps: list[TopicCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicCycle) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[TopicCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_cycle_engine(flags: Registry) -> TopicCycleEngine:
    return TopicCycleEngine(
        steps=[PercentTopicCycleAdjuster(percent=3.0), RoundingTopicCycleAdjuster(step=0.05), TopicCycleRevisionOffsetAdjuster(weight=1.2), FlaggedTopicCycleAdjuster(flags=flags, flag="topic-cycle-primary", percent=3.7), CapTopicCycleAdjuster(cap=3269.0), TieredTopicCycleAdjuster(bounds=[223.0, 3588.0, 9319.0], rates=[0.95, 0.94, 1.09])],
        trace=[],
        floor=4.9,
        ceiling=74429.9,
    )


def probe_topic_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
