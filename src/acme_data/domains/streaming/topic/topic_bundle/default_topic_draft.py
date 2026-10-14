"""Default topic drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultTopicDraftStatus(StrEnum):
    """Where a default topic draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultTopicDraft:
    """A default topic draft. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    ceiling: float
    threshold: float
    row_count: int
    floor_value: float
    country: str
    grace_days: int
    discount: float
    status: DefaultTopicDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultTopicDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultTopicDraftStatus) -> bool:
        match self.status:
            case DefaultTopicDraftStatus.IDLE:
                return next_ == DefaultTopicDraftStatus.DRAINING
            case DefaultTopicDraftStatus.WARMING:
                return next_ == DefaultTopicDraftStatus.DRAINING or next_ == DefaultTopicDraftStatus.STOPPED
            case DefaultTopicDraftStatus.READY:
                return next_ == DefaultTopicDraftStatus.STOPPED
            case DefaultTopicDraftStatus.DRAINING:
                return next_ == DefaultTopicDraftStatus.STOPPED
        return False

    def move_to(self, next_: DefaultTopicDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default topic draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) + self.floor_value, 2)

    def copy(self) -> DefaultTopicDraft:
        return DefaultTopicDraft(
            code=self.code,
            title=self.title,
            channel=self.channel,
            ceiling=self.ceiling,
            threshold=self.threshold,
            row_count=self.row_count,
            floor_value=self.floor_value,
            country=self.country,
            grace_days=self.grace_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_topic_draft(code: str, title: str) -> DefaultTopicDraft:
    """Starts a default topic draft in status idle."""
    return DefaultTopicDraft(
        code=code,
        title=title,
        channel="",
        ceiling=0.0,
        threshold=0.0,
        row_count=0,
        floor_value=0.0,
        country="",
        grace_days=0,
        discount=0.0,
        status=DefaultTopicDraftStatus.IDLE,
    )


class DefaultTopicDraftRule(Protocol):
    """A rule a default topic draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultTopicDraft) -> list[str]: ...


@dataclass
class DefaultTopicDraftRequiredCountryRule:
    message: str

    def check(self, item: DefaultTopicDraft) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicDraftCodeLengthRule:
    max_length: int

    def check(self, item: DefaultTopicDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultTopicDraftRequiredChannelRule:
    message: str

    def check(self, item: DefaultTopicDraft) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicDraftRequiredTitleRule:
    message: str

    def check(self, item: DefaultTopicDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultTopicDraftValidator:
    """Runs every rule of a default topic draft."""

    rules: list[DefaultTopicDraftRule]

    def validate(self, item: DefaultTopicDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultTopicDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultTopicDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_topic_draft_validator() -> DefaultTopicDraftValidator:
    return DefaultTopicDraftValidator(
        rules=[DefaultTopicDraftRequiredCountryRule(message="default topic draft needs this field"), DefaultTopicDraftCodeLengthRule(max_length=120), DefaultTopicDraftRequiredChannelRule(message="default topic draft needs a value"), DefaultTopicDraftRequiredTitleRule(message="default topic draft needs an entry")],
    )


class DefaultTopicDraftStore(Protocol):
    """Keeps default topic drafts by code."""

    def find(self, code: str) -> DefaultTopicDraft | None: ...

    def save(self, item: DefaultTopicDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultTopicDraft]: ...


@dataclass
class MemoryDefaultTopicDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultTopicDraft]
    order: list[str]

    def find(self, code: str) -> DefaultTopicDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultTopicDraft) -> None:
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

    def list(self) -> list[DefaultTopicDraft]:
        out: list[DefaultTopicDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_topic_draft_store() -> DefaultTopicDraftStore:
    return MemoryDefaultTopicDraftStore(items={}, order=[])


@dataclass
class CachedDefaultTopicDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultTopicDraftStore
    entries: dict[str, DefaultTopicDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultTopicDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultTopicDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultTopicDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultTopicDraft]:
        return self.inner.list()


def new_cached_default_topic_draft_store(
    inner: MemoryDefaultTopicDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultTopicDraftStore:
    return CachedDefaultTopicDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultTopicDraftQuery:
    """Selects default topic drafts. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultTopicDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultTopicDraft]) -> list[DefaultTopicDraft]:
        matched: list[DefaultTopicDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_topic_drafts(
    store: DefaultTopicDraftStore,
    query: DefaultTopicDraftQuery,
) -> list[DefaultTopicDraft]:
    return query.apply(store.list())


class DefaultTopicDraftFactor(Protocol):
    """One step of the default topic draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultTopicDraft, value: float) -> float: ...


@dataclass
class PercentDefaultTopicDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultTopicDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultTopicDraftCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: DefaultTopicDraft, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RoundingDefaultTopicDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultTopicDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultTopicDraftEngine:
    """Runs the default topic draft steps in order and keeps a trace of each."""

    steps: list[DefaultTopicDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultTopicDraft) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultTopicDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_topic_draft_engine() -> DefaultTopicDraftEngine:
    return DefaultTopicDraftEngine(
        steps=[PercentDefaultTopicDraftAdjuster(percent=-13.2), DefaultTopicDraftCeilingOffsetAdjuster(weight=0.96), RoundingDefaultTopicDraftAdjuster(step=0.25)],
        trace=[],
        floor=4.0,
        ceiling=11086.7,
    )


@dataclass
class DefaultTopicDraftManager:
    """Moves default topic drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultTopicDraftStore
    validator: DefaultTopicDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultTopicDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultTopicDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultTopicDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default topic draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_default_topic_draft_manager(store: DefaultTopicDraftStore, clock: Clock) -> DefaultTopicDraftManager:
    return DefaultTopicDraftManager(
        store=store,
        validator=default_default_topic_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_topic_draft_engine(),
    )


def classify_default_topic_draft(score: float) -> str:
    """Names the band a default topic draft score falls in."""
    if score < 19.0:
        return "high"
    if score < 61.3:
        return "low"
    if score < 95.5:
        return "watch"
    return "elevated"


def probe_default_topic_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-topic-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
