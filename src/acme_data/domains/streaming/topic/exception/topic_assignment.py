"""Topic assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicAssignmentStatus(StrEnum):
    """Where a topic assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TopicAssignment:
    """A topic assignment as the topic team keeps it."""

    code: str
    title: str
    tags: list[str]
    duration_minutes: int
    grace_days: int
    status: TopicAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TopicAssignmentStatus) -> bool:
        match self.status:
            case TopicAssignmentStatus.IDLE:
                return next_ == TopicAssignmentStatus.READY or next_ == TopicAssignmentStatus.DRAINING
            case TopicAssignmentStatus.WARMING:
                match next_:
                    case TopicAssignmentStatus.READY | TopicAssignmentStatus.DRAINING:
                        return True
                return False
            case TopicAssignmentStatus.READY:
                match next_:
                    case TopicAssignmentStatus.STOPPED:
                        return True
                return False
            case TopicAssignmentStatus.DRAINING:
                match next_:
                    case TopicAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) - float(self.grace_days), 2)

    def copy(self) -> TopicAssignment:
        return TopicAssignment(
            code=self.code,
            title=self.title,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_assignment(code: str, title: str) -> TopicAssignment:
    """Starts a topic assignment in status idle."""
    return TopicAssignment(
        code=code,
        title=title,
        tags=[],
        duration_minutes=0,
        grace_days=0,
        status=TopicAssignmentStatus.IDLE,
    )


class TopicAssignmentRule(Protocol):
    """A rule a topic assignment must pass. Check returns its problems, or none."""

    def check(self, item: TopicAssignment) -> list[str]: ...


@dataclass
class TopicAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TopicAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class TopicAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: TopicAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: TopicAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TopicAssignment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class TopicAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: TopicAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TopicAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TopicAssignmentValidator:
    """Runs every rule of a topic assignment."""

    rules: list[TopicAssignmentRule]

    def validate(self, item: TopicAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_assignment_validator() -> TopicAssignmentValidator:
    return TopicAssignmentValidator(
        rules=[TopicAssignmentAllowedTitleRule(allowed=[]), TopicAssignmentTitleLengthRule(max_length=64), TopicAssignmentCodePrefixRule(prefix="X"), TopicAssignmentDurationMinutesRangeRule(min=80, max=80), TopicAssignmentCodeLengthRule(max_length=1000), TopicAssignmentTagsLimitRule(max_count=255, banned=[])],
    )


class TopicAssignmentStore(Protocol):
    """Keeps topic assignments by code."""

    def find(self, code: str) -> TopicAssignment | None: ...

    def save(self, item: TopicAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicAssignment]: ...


@dataclass
class MemoryTopicAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicAssignment]
    order: list[str]

    def find(self, code: str) -> TopicAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicAssignment) -> None:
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

    def list(self) -> list[TopicAssignment]:
        out: list[TopicAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_assignment_store() -> TopicAssignmentStore:
    return MemoryTopicAssignmentStore(items={}, order=[])


@dataclass
class CachedTopicAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicAssignmentStore
    entries: dict[str, TopicAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicAssignment]:
        return self.inner.list()


def new_cached_topic_assignment_store(
    inner: MemoryTopicAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TopicAssignmentStore:
    return CachedTopicAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicAssignmentQuery:
    """Selects topic assignments. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicAssignment]) -> list[TopicAssignment]:
        matched: list[TopicAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_assignments(store: TopicAssignmentStore, query: TopicAssignmentQuery) -> list[TopicAssignment]:
    return query.apply(store.list())


class TopicAssignmentStep(Protocol):
    """One step of the topic assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicAssignment, value: float) -> float: ...


@dataclass
class TieredTopicAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleTopicAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TopicAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicAssignmentGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: TopicAssignment, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingTopicAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TopicAssignmentEngine:
    """Runs the topic assignment steps in order and keeps a trace of each."""

    steps: list[TopicAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicAssignment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_assignment_engine() -> TopicAssignmentEngine:
    return TopicAssignmentEngine(
        steps=[TieredTopicAssignmentAdjuster(bounds=[3920.0, 4629.0, 5682.0, 8594.0], rates=[0.81, 0.81, 0.97, 0.97]), TitleTopicAssignmentAdjuster(factors={"south": 1.33, "north": 1.39}), TopicAssignmentGraceDaysOffsetAdjuster(weight=1.44), RoundingTopicAssignmentAdjuster(step=0.1)],
        trace=[],
        floor=4.1,
        ceiling=87468.5,
    )


def probe_topic_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_topic_assignment_code(code: str) -> str:
    """Puts a topic assignment code in its canonical TA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TA-"):
        return clean
    return f"TA-{clean.replace(' ', '-')}"
