"""Topic baselines: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TopicBaselineStatus(StrEnum):
    """Where a topic baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicBaseline:
    """The record of a topic baseline and its current status."""

    code: str
    name: str
    score: float
    dataset_id: str
    title: str
    region: str
    status: TopicBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicBaselineStatus) -> bool:
        match self.status:
            case TopicBaselineStatus.CREATED:
                return next_ == TopicBaselineStatus.RETIRED
            case TopicBaselineStatus.VALIDATED:
                match next_:
                    case TopicBaselineStatus.PUBLISHED | TopicBaselineStatus.RETIRED:
                        return True
                return False
            case TopicBaselineStatus.PUBLISHED:
                match next_:
                    case TopicBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'topic baseline'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> TopicBaseline:
        return TopicBaseline(
            code=self.code,
            name=self.name,
            score=self.score,
            dataset_id=self.dataset_id,
            title=self.title,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_topic_baseline(code: str, name: str) -> TopicBaseline:
    """Starts a topic baseline in status created."""
    return TopicBaseline(
        code=code,
        name=name,
        score=0.0,
        dataset_id="",
        title="",
        region="",
        status=TopicBaselineStatus.CREATED,
    )


class TopicBaselineRule(Protocol):
    """A rule a topic baseline must pass. Check returns its problems, or none."""

    def check(self, item: TopicBaseline) -> list[str]: ...


@dataclass
class TopicBaselineRequiredCodeRule:
    message: str

    def check(self, item: TopicBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicBaselineCodeLengthRule:
    max_length: int

    def check(self, item: TopicBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBaselineTitleLengthRule:
    max_length: int

    def check(self, item: TopicBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBaselineAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TopicBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class TopicBaselineRequiredNameRule:
    message: str

    def check(self, item: TopicBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicBaselineRequiredDatasetIdRule:
    message: str

    def check(self, item: TopicBaseline) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicBaselineValidator:
    """Runs every rule of a topic baseline."""

    rules: list[TopicBaselineRule]

    def validate(self, item: TopicBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_baseline_validator() -> TopicBaselineValidator:
    return TopicBaselineValidator(
        rules=[TopicBaselineRequiredCodeRule(message="topic baseline needs a value"), TopicBaselineCodeLengthRule(max_length=3600), TopicBaselineTitleLengthRule(max_length=64), TopicBaselineAllowedTitleRule(allowed=["adaptive", "rolling", "tiered"]), TopicBaselineRequiredNameRule(message="topic baseline needs this field"), TopicBaselineRequiredDatasetIdRule(message="topic baseline needs an entry")],
    )


class TopicBaselineStore(Protocol):
    """Keeps topic baselines by code."""

    def find(self, code: str) -> TopicBaseline | None: ...

    def save(self, item: TopicBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicBaseline]: ...


@dataclass
class MemoryTopicBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicBaseline]
    order: list[str]

    def find(self, code: str) -> TopicBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicBaseline) -> None:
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

    def list(self) -> list[TopicBaseline]:
        out: list[TopicBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_baseline_store() -> TopicBaselineStore:
    return MemoryTopicBaselineStore(items={}, order=[])


@dataclass
class CachedTopicBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicBaselineStore
    entries: dict[str, TopicBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicBaseline]:
        return self.inner.list()


def new_cached_topic_baseline_store(inner: MemoryTopicBaselineStore, ttl: int, clock: Clock) -> TopicBaselineStore:
    return CachedTopicBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicBaselineQuery:
    """Selects topic baselines. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicBaseline]) -> list[TopicBaseline]:
        matched: list[TopicBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_baselines(store: TopicBaselineStore, query: TopicBaselineQuery) -> list[TopicBaseline]:
    return query.apply(store.list())


class TopicBaselineFactor(Protocol):
    """One step of the topic baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicBaseline, value: float) -> float: ...


@dataclass
class TieredTopicBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTopicBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTopicBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionTopicBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTopicBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTopicBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicBaselineEngine:
    """Runs the topic baseline steps in order and keeps a trace of each."""

    steps: list[TopicBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicBaseline) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TopicBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_baseline_engine(flags: Registry) -> TopicBaselineEngine:
    return TopicBaselineEngine(
        steps=[TieredTopicBaselineAdjuster(bounds=[246.0, 1796.0], rates=[1.2, 0.96]), PercentTopicBaselineAdjuster(percent=-22.2), CapTopicBaselineAdjuster(cap=8846.0), RegionTopicBaselineAdjuster(factors={"online": 1.37, "east": 1.19}), MinimumTopicBaselineAdjuster(minimum=19.1), FlaggedTopicBaselineAdjuster(flags=flags, flag="topic-baseline-pending", percent=2.3)],
        trace=[],
        floor=4.4,
        ceiling=28678.9,
    )


@dataclass
class TopicBaselineManager:
    """Moves topic baselines through their life cycle and keeps a journal of what it did."""

    store: TopicBaselineStore
    validator: TopicBaselineValidator
    clock: Clock
    journal: list[str]
    engine: TopicBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic baseline {code} not found")
        result = self.engine.evaluate(item)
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


def new_topic_baseline_manager(store: TopicBaselineStore, clock: Clock, flags: Registry) -> TopicBaselineManager:
    return TopicBaselineManager(
        store=store,
        validator=default_topic_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_baseline_engine(flags),
    )


def merge_topic_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
