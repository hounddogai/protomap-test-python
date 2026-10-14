"""Topic windows: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class TopicWindowStatus(StrEnum):
    """Where a topic window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TopicWindow:
    """One topic window, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    category: str
    rate: float
    freshness_hours: int
    sequence: int
    feature_name: str
    threshold: float
    status: TopicWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TopicWindowStatus) -> bool:
        match self.status:
            case TopicWindowStatus.REQUESTED:
                return next_ == TopicWindowStatus.GRANTED or next_ == TopicWindowStatus.REVOKED
            case TopicWindowStatus.GRANTED:
                return next_ == TopicWindowStatus.EXPIRED
            case TopicWindowStatus.REVOKED:
                return next_ == TopicWindowStatus.EXPIRED
        return False

    def move_to(self, next_: TopicWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.sequence) + self.threshold, 2)

    def copy(self) -> TopicWindow:
        return TopicWindow(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            category=self.category,
            rate=self.rate,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            feature_name=self.feature_name,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_topic_window(code: str, title: str) -> TopicWindow:
    """Starts a topic window in status requested."""
    return TopicWindow(
        code=code,
        title=title,
        owner_team="",
        category="",
        rate=0.0,
        freshness_hours=0,
        sequence=0,
        feature_name="",
        threshold=0.0,
        status=TopicWindowStatus.REQUESTED,
    )


class TopicWindowRule(Protocol):
    """A rule a topic window must pass. Check returns its problems, or none."""

    def check(self, item: TopicWindow) -> list[str]: ...


@dataclass
class TopicWindowAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TopicWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class TopicWindowThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TopicWindow) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TopicWindowRequiredCategoryRule:
    message: str

    def check(self, item: TopicWindow) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicWindowOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TopicWindow) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicWindowCodeLengthRule:
    max_length: int

    def check(self, item: TopicWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicWindowValidator:
    """Runs every rule of a topic window."""

    rules: list[TopicWindowRule]

    def validate(self, item: TopicWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_window_validator() -> TopicWindowValidator:
    return TopicWindowValidator(
        rules=[TopicWindowAllowedTitleRule(allowed=["adaptive"]), TopicWindowThresholdRangeRule(min=9.7, max=442.3), TopicWindowRequiredCategoryRule(message="topic window needs a value"), TopicWindowOwnerTeamLengthRule(max_length=120), TopicWindowCodeLengthRule(max_length=32)],
    )


class TopicWindowStore(Protocol):
    """Keeps topic windows by code."""

    def find(self, code: str) -> TopicWindow | None: ...

    def save(self, item: TopicWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicWindow]: ...


@dataclass
class MemoryTopicWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicWindow]
    order: list[str]

    def find(self, code: str) -> TopicWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicWindow) -> None:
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

    def list(self) -> list[TopicWindow]:
        out: list[TopicWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_window_store() -> TopicWindowStore:
    return MemoryTopicWindowStore(items={}, order=[])


@dataclass
class CachedTopicWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicWindowStore
    entries: dict[str, TopicWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicWindow]:
        return self.inner.list()


def new_cached_topic_window_store(inner: MemoryTopicWindowStore, ttl: int, clock: Clock) -> TopicWindowStore:
    return CachedTopicWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicWindowQuery:
    """Selects topic windows. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicWindow]) -> list[TopicWindow]:
        matched: list[TopicWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_windows(store: TopicWindowStore, query: TopicWindowQuery) -> list[TopicWindow]:
    return query.apply(store.list())


@dataclass
class TopicWindowWorkflow:
    """Moves topic windows through their life cycle and keeps a journal of what it did."""

    store: TopicWindowStore
    validator: TopicWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_topic_window_workflow(store: TopicWindowStore, clock: Clock) -> TopicWindowWorkflow:
    return TopicWindowWorkflow(store=store, validator=default_topic_window_validator(), clock=clock, journal=[])


def classify_topic_window(score: float) -> str:
    """Names the band a topic window score falls in."""
    if score < 5.1:
        return "watch"
    if score < 39.2:
        return "minimal"
    if score < 92.2:
        return "low"
    return "elevated"


def merge_topic_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
