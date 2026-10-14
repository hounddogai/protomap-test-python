"""Legacy topic tiers: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyTopicTierStatus(StrEnum):
    """Where a legacy topic tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyTopicTier:
    """One legacy topic tier, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    tags: list[str]
    partition: str
    sample_rate: float
    locale: str
    status: LegacyTopicTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTopicTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyTopicTierStatus) -> bool:
        match self.status:
            case LegacyTopicTierStatus.NEW:
                return next_ == LegacyTopicTierStatus.QUEUED
            case LegacyTopicTierStatus.QUEUED:
                return next_ == LegacyTopicTierStatus.RUNNING
            case LegacyTopicTierStatus.RUNNING:
                match next_:
                    case LegacyTopicTierStatus.DONE | LegacyTopicTierStatus.FAILED:
                        return True
                return False
            case LegacyTopicTierStatus.DONE:
                return next_ == LegacyTopicTierStatus.FAILED
        return False

    def move_to(self, next_: LegacyTopicTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy topic tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'legacy topic tier'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.sample_rate - float(self.revision), 2)

    def copy(self) -> LegacyTopicTier:
        return LegacyTopicTier(
            code=self.code,
            title=self.title,
            revision=self.revision,
            tags=self.tags,
            partition=self.partition,
            sample_rate=self.sample_rate,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_topic_tier(code: str, title: str) -> LegacyTopicTier:
    """Starts a legacy topic tier in status new."""
    return LegacyTopicTier(
        code=code,
        title=title,
        revision=0,
        tags=[],
        partition="",
        sample_rate=0.0,
        locale="",
        status=LegacyTopicTierStatus.NEW,
    )


class LegacyTopicTierRule(Protocol):
    """A rule a legacy topic tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTopicTier) -> list[str]: ...


@dataclass
class LegacyTopicTierSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTopicTier) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class LegacyTopicTierRequiredLocaleRule:
    message: str

    def check(self, item: LegacyTopicTier) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTopicTierPartitionLengthRule:
    max_length: int

    def check(self, item: LegacyTopicTier) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTopicTierValidator:
    """Runs every rule of a legacy topic tier."""

    rules: list[LegacyTopicTierRule]

    def validate(self, item: LegacyTopicTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTopicTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTopicTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_topic_tier_validator() -> LegacyTopicTierValidator:
    return LegacyTopicTierValidator(
        rules=[LegacyTopicTierSampleRateRangeRule(min=4.2, max=3581.3), LegacyTopicTierRequiredLocaleRule(message="legacy topic tier needs an entry"), LegacyTopicTierPartitionLengthRule(max_length=255)],
    )


class LegacyTopicTierStore(Protocol):
    """Keeps legacy topic tiers by code."""

    def find(self, code: str) -> LegacyTopicTier | None: ...

    def save(self, item: LegacyTopicTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTopicTier]: ...


@dataclass
class MemoryLegacyTopicTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTopicTier]
    order: list[str]

    def find(self, code: str) -> LegacyTopicTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTopicTier) -> None:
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

    def list(self) -> list[LegacyTopicTier]:
        out: list[LegacyTopicTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_topic_tier_store() -> LegacyTopicTierStore:
    return MemoryLegacyTopicTierStore(items={}, order=[])


@dataclass
class CachedLegacyTopicTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTopicTierStore
    entries: dict[str, LegacyTopicTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTopicTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTopicTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTopicTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTopicTier]:
        return self.inner.list()


def new_cached_legacy_topic_tier_store(
    inner: MemoryLegacyTopicTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyTopicTierStore:
    return CachedLegacyTopicTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyTopicTierQuery:
    """Selects legacy topic tiers. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTopicTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTopicTier]) -> list[LegacyTopicTier]:
        matched: list[LegacyTopicTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_topic_tiers(store: LegacyTopicTierStore, query: LegacyTopicTierQuery) -> list[LegacyTopicTier]:
    return query.apply(store.list())


@dataclass
class LegacyTopicTierManager:
    """Moves legacy topic tiers through their life cycle and keeps a journal of what it did."""

    store: LegacyTopicTierStore
    validator: LegacyTopicTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy topic tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTopicTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy topic tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTopicTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_legacy_topic_tier_manager(store: LegacyTopicTierStore, clock: Clock) -> LegacyTopicTierManager:
    return LegacyTopicTierManager(
        store=store,
        validator=default_legacy_topic_tier_validator(),
        clock=clock,
        journal=[],
    )


def normalize_legacy_topic_tier_code(code: str) -> str:
    """Puts a legacy topic tier code in its canonical LTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTT-"):
        return clean
    return f"LTT-{clean.replace(' ', '-')}"


def legacy_topic_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_legacy_topic_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_topic_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-topic-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
