"""Consumer lag tiers: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.allocation.adaptive_replay_allocation import AdaptiveReplayAllocation
from acme_data.domains.streaming.replay.allocation.manual_replay_tier import normalize_manual_replay_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ConsumerLagTierStatus(StrEnum):
    """Where a consumer lag tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagTier:
    """A consumer lag tier. Its code is unique within a tenant."""

    code: str
    name: str
    tags: list[str]
    currency: str
    checksum: str
    active: bool
    pinned: bool
    score: float
    status: ConsumerLagTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagTierStatus) -> bool:
        match self.status:
            case ConsumerLagTierStatus.DRAFT:
                match next_:
                    case ConsumerLagTierStatus.ACTIVE | ConsumerLagTierStatus.SUSPENDED:
                        return True
                return False
            case ConsumerLagTierStatus.PENDING:
                return next_ == ConsumerLagTierStatus.SUSPENDED
            case ConsumerLagTierStatus.ACTIVE:
                match next_:
                    case ConsumerLagTierStatus.SUSPENDED | ConsumerLagTierStatus.CLOSED:
                        return True
                return False
            case ConsumerLagTierStatus.SUSPENDED:
                match next_:
                    case ConsumerLagTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ConsumerLagTier:
        return ConsumerLagTier(
            code=self.code,
            name=self.name,
            tags=self.tags,
            currency=self.currency,
            checksum=self.checksum,
            active=self.active,
            pinned=self.pinned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_tier(code: str, name: str) -> ConsumerLagTier:
    """Starts a consumer lag tier in status draft."""
    return ConsumerLagTier(
        code=code,
        name=name,
        tags=[],
        currency="",
        checksum="",
        active=False,
        pinned=False,
        score=0.0,
        status=ConsumerLagTierStatus.DRAFT,
    )


class ConsumerLagTierRule(Protocol):
    """A rule a consumer lag tier must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagTier) -> list[str]: ...


@dataclass
class ConsumerLagTierActiveGuardRule:
    limit: float

    def check(self, item: ConsumerLagTier) -> list[str]:
        if item.active and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while active"]
        return []


@dataclass
class ConsumerLagTierRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ConsumerLagTierNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagTierValidator:
    """Runs every rule of a consumer lag tier."""

    rules: list[ConsumerLagTierRule]

    def validate(self, item: ConsumerLagTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_tier_validator() -> ConsumerLagTierValidator:
    return ConsumerLagTierValidator(
        rules=[ConsumerLagTierActiveGuardRule(limit=5.0), ConsumerLagTierRequiredCodeRule(message="consumer lag tier needs an entry"), ConsumerLagTierAllowedCodeRule(allowed=["regional"]), ConsumerLagTierNameLengthRule(max_length=255)],
    )


class ConsumerLagTierStore(Protocol):
    """Keeps consumer lag tiers by code."""

    def find(self, code: str) -> ConsumerLagTier | None: ...

    def save(self, item: ConsumerLagTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagTier]: ...


@dataclass
class MemoryConsumerLagTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagTier]
    order: list[str]

    def find(self, code: str) -> ConsumerLagTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagTier) -> None:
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

    def list(self) -> list[ConsumerLagTier]:
        out: list[ConsumerLagTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_tier_store() -> ConsumerLagTierStore:
    return MemoryConsumerLagTierStore(items={}, order=[])


@dataclass
class CachedConsumerLagTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagTierStore
    entries: dict[str, ConsumerLagTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagTier]:
        return self.inner.list()


def new_cached_consumer_lag_tier_store(
    inner: MemoryConsumerLagTierStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagTierStore:
    return CachedConsumerLagTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagTierQuery:
    """Selects consumer lag tiers. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagTier]) -> list[ConsumerLagTier]:
        matched: list[ConsumerLagTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_tiers(store: ConsumerLagTierStore, query: ConsumerLagTierQuery) -> list[ConsumerLagTier]:
    return query.apply(store.list())


class ConsumerLagTierFactor(Protocol):
    """One step of the consumer lag tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagTier, value: float) -> float: ...


@dataclass
class PercentConsumerLagTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameConsumerLagTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsumerLagTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsumerLagTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsumerLagTierEngine:
    """Runs the consumer lag tier steps in order and keeps a trace of each."""

    steps: list[ConsumerLagTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagTier) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_tier_engine() -> ConsumerLagTierEngine:
    return ConsumerLagTierEngine(
        steps=[PercentConsumerLagTierAdjuster(percent=14.3), NameConsumerLagTierAdjuster(factors={"east": 0.8}), CapConsumerLagTierAdjuster(cap=41017.0)],
        trace=[],
        floor=4.5,
        ceiling=6995.5,
    )


def normalize_consumer_lag_tier_code(code: str) -> str:
    """Puts a consumer lag tier code in its canonical CLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLT-"):
        return clean
    return f"CLT-{clean.replace(' ', '-')}"


def consumer_lag_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_tier_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_consumer_lag_tier(score: float) -> str:
    """Names the band a consumer lag tier score falls in."""
    if score < 26.1:
        return "watch"
    if score < 29.2:
        return "medium"
    if score < 67.3:
        return "low"
    if score < 96.1:
        return "critical"
    return "minimal"


def summarize_adaptive_replay_allocations_for_tier(items: list[AdaptiveReplayAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_consumer_lag_tiers_from_allocation(items: list[AdaptiveReplayAllocation]) -> list[ConsumerLagTier]:
    out: list[ConsumerLagTier] = []
    for item in items:
        derived = new_consumer_lag_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_consumer_lag_tier(item: ConsumerLagTier) -> str:
    return normalize_manual_replay_tier_code(item.code)
