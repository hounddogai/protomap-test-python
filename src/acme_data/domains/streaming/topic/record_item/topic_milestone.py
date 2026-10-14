"""Topic milestones: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicMilestoneStatus(StrEnum):
    """Where a topic milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TopicMilestone:
    """One topic milestone, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    timezone: str
    sequence: int
    capacity: int
    checksum: str
    accuracy: float
    locale: str
    status: TopicMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TopicMilestoneStatus) -> bool:
        match self.status:
            case TopicMilestoneStatus.DRAFT:
                return next_ == TopicMilestoneStatus.CLOSED
            case TopicMilestoneStatus.PENDING:
                match next_:
                    case TopicMilestoneStatus.SUSPENDED | TopicMilestoneStatus.CLOSED:
                        return True
                return False
            case TopicMilestoneStatus.ACTIVE:
                return next_ == TopicMilestoneStatus.CLOSED
            case TopicMilestoneStatus.SUSPENDED:
                match next_:
                    case TopicMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.accuracy + float(self.capacity), 2)

    def copy(self) -> TopicMilestone:
        return TopicMilestone(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            timezone=self.timezone,
            sequence=self.sequence,
            capacity=self.capacity,
            checksum=self.checksum,
            accuracy=self.accuracy,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_topic_milestone(code: str, title: str) -> TopicMilestone:
    """Starts a topic milestone in status draft."""
    return TopicMilestone(
        code=code,
        title=title,
        ends_at=0,
        timezone="",
        sequence=0,
        capacity=0,
        checksum="",
        accuracy=0.0,
        locale="",
        status=TopicMilestoneStatus.DRAFT,
    )


class TopicMilestoneRule(Protocol):
    """A rule a topic milestone must pass. Check returns its problems, or none."""

    def check(self, item: TopicMilestone) -> list[str]: ...


@dataclass
class TopicMilestoneAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: TopicMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is expired"]
        return []


@dataclass
class TopicMilestoneCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TopicMilestone) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicMilestoneRequiredTimezoneRule:
    message: str

    def check(self, item: TopicMilestone) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: TopicMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicMilestoneAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: TopicMilestone) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicMilestoneValidator:
    """Runs every rule of a topic milestone."""

    rules: list[TopicMilestoneRule]

    def validate(self, item: TopicMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_milestone_validator() -> TopicMilestoneValidator:
    return TopicMilestoneValidator(
        rules=[TopicMilestoneAllowedLocaleRule(allowed=["legacy", "primary", "lenient"]), TopicMilestoneCapacityRangeRule(min=120, max=255), TopicMilestoneRequiredTimezoneRule(message="topic milestone needs a value"), TopicMilestoneCodeLengthRule(max_length=255), TopicMilestoneAccuracyRangeRule(min=5.0, max=1725.7)],
    )


class TopicMilestoneStore(Protocol):
    """Keeps topic milestones by code."""

    def find(self, code: str) -> TopicMilestone | None: ...

    def save(self, item: TopicMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicMilestone]: ...


@dataclass
class MemoryTopicMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicMilestone]
    order: list[str]

    def find(self, code: str) -> TopicMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicMilestone) -> None:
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

    def list(self) -> list[TopicMilestone]:
        out: list[TopicMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_milestone_store() -> TopicMilestoneStore:
    return MemoryTopicMilestoneStore(items={}, order=[])


@dataclass
class CachedTopicMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicMilestoneStore
    entries: dict[str, TopicMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicMilestone]:
        return self.inner.list()


def new_cached_topic_milestone_store(
    inner: MemoryTopicMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TopicMilestoneStore:
    return CachedTopicMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicMilestoneQuery:
    """Selects topic milestones. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicMilestone]) -> list[TopicMilestone]:
        matched: list[TopicMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_milestones(store: TopicMilestoneStore, query: TopicMilestoneQuery) -> list[TopicMilestone]:
    return query.apply(store.list())


class TopicMilestoneStep(Protocol):
    """One step of the topic milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicMilestone, value: float) -> float: ...


@dataclass
class CapTopicMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleTopicMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TopicMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTopicMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTopicMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicMilestoneCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: TopicMilestone, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TopicMilestoneEngine:
    """Runs the topic milestone steps in order and keeps a trace of each."""

    steps: list[TopicMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TopicMilestone) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_topic_milestone_engine() -> TopicMilestoneEngine:
    return TopicMilestoneEngine(
        steps=[CapTopicMilestoneAdjuster(cap=26767.0), LocaleTopicMilestoneAdjuster(factors={"south": 1.31, "retail": 1.18}), RoundingTopicMilestoneAdjuster(step=0.25), PercentTopicMilestoneAdjuster(percent=22.9), TopicMilestoneCapacityOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=2.2,
        ceiling=78043.4,
    )


@dataclass
class TopicMilestoneView:
    """How screens and exports show a topic milestone."""

    code_text: str
    title_text: str
    ends_at: str
    timezone: str
    sequence: str
    capacity: str
    checksum: str
    accuracy: str
    locale_text: str
    status_label: str


def to_topic_milestone_view(item: TopicMilestone) -> TopicMilestoneView:
    return TopicMilestoneView(
        code_text=item.code,
        title_text=item.title,
        ends_at=str(item.ends_at),
        timezone=item.timezone,
        sequence=str(item.sequence),
        capacity=str(item.capacity),
        checksum=item.checksum,
        accuracy=format(item.accuracy, ".2f"),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_topic_milestone_views(items: list[TopicMilestone]) -> list[TopicMilestoneView]:
    views: list[TopicMilestoneView] = []
    for item in items:
        views.append(to_topic_milestone_view(item))
    return views


def sum_topic_milestone_view(view: TopicMilestoneView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_sequence = int(view.sequence)
    parsed_capacity = int(view.capacity)
    return float(parsed_ends_at) + float(parsed_sequence) + float(parsed_capacity)


@dataclass
class TopicMilestoneManager:
    """Moves topic milestones through their life cycle and keeps a journal of what it did."""

    store: TopicMilestoneStore
    validator: TopicMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: TopicMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_topic_milestone_manager(store: TopicMilestoneStore, clock: Clock) -> TopicMilestoneManager:
    return TopicMilestoneManager(
        store=store,
        validator=default_topic_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_milestone_engine(),
    )


def probe_topic_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_topic_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_topic_milestone_code(code: str) -> str:
    """Puts a topic milestone code in its canonical TM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TM-"):
        return clean
    return f"TM-{clean.replace(' ', '-')}"
