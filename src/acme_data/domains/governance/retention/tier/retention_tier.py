"""Retention tiers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class RetentionTierStatus(StrEnum):
    """Where a retention tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RetentionTier:
    """A retention tier as the retention team keeps it."""

    code: str
    name: str
    score: float
    active: bool
    capacity: int
    quantity: int
    threshold: float
    status: RetentionTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RetentionTierStatus) -> bool:
        match self.status:
            case RetentionTierStatus.NEW:
                match next_:
                    case RetentionTierStatus.QUEUED | RetentionTierStatus.RUNNING:
                        return True
                return False
            case RetentionTierStatus.QUEUED:
                match next_:
                    case RetentionTierStatus.RUNNING:
                        return True
                return False
            case RetentionTierStatus.RUNNING:
                match next_:
                    case RetentionTierStatus.FAILED:
                        return True
                return False
            case RetentionTierStatus.DONE:
                match next_:
                    case RetentionTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(self.threshold - float(self.quantity), 2)

    def copy(self) -> RetentionTier:
        return RetentionTier(
            code=self.code,
            name=self.name,
            score=self.score,
            active=self.active,
            capacity=self.capacity,
            quantity=self.quantity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_tier(code: str, name: str) -> RetentionTier:
    """Starts a retention tier in status new."""
    return RetentionTier(
        code=code,
        name=name,
        score=0.0,
        active=False,
        capacity=0,
        quantity=0,
        threshold=0.0,
        status=RetentionTierStatus.NEW,
    )


class RetentionTierRule(Protocol):
    """A rule a retention tier must pass. Check returns its problems, or none."""

    def check(self, item: RetentionTier) -> list[str]: ...


@dataclass
class RetentionTierCodeLengthRule:
    max_length: int

    def check(self, item: RetentionTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionTierAllowedNameRule:
    allowed: list[str]

    def check(self, item: RetentionTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class RetentionTierCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RetentionTier) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RetentionTierRequiredNameRule:
    message: str

    def check(self, item: RetentionTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionTierRequiredCodeRule:
    message: str

    def check(self, item: RetentionTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionTierThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RetentionTier) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionTierValidator:
    """Runs every rule of a retention tier."""

    rules: list[RetentionTierRule]

    def validate(self, item: RetentionTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_tier_validator() -> RetentionTierValidator:
    return RetentionTierValidator(
        rules=[RetentionTierCodeLengthRule(max_length=255), RetentionTierAllowedNameRule(allowed=["global"]), RetentionTierCapacityRangeRule(min=16, max=80), RetentionTierRequiredNameRule(message="retention tier needs a value"), RetentionTierRequiredCodeRule(message="retention tier needs an entry"), RetentionTierThresholdRangeRule(min=8.7, max=4952.3)],
    )


class RetentionTierStore(Protocol):
    """Keeps retention tiers by code."""

    def find(self, code: str) -> RetentionTier | None: ...

    def save(self, item: RetentionTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionTier]: ...


@dataclass
class MemoryRetentionTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionTier]
    order: list[str]

    def find(self, code: str) -> RetentionTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionTier) -> None:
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

    def list(self) -> list[RetentionTier]:
        out: list[RetentionTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_tier_store() -> RetentionTierStore:
    return MemoryRetentionTierStore(items={}, order=[])


@dataclass
class CachedRetentionTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionTierStore
    entries: dict[str, RetentionTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionTier]:
        return self.inner.list()


def new_cached_retention_tier_store(inner: MemoryRetentionTierStore, ttl: int, clock: Clock) -> RetentionTierStore:
    return CachedRetentionTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionTierQuery:
    """Selects retention tiers. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionTier]) -> list[RetentionTier]:
        matched: list[RetentionTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_tiers(store: RetentionTierStore, query: RetentionTierQuery) -> list[RetentionTier]:
    return query.apply(store.list())


class RetentionTierModifier(Protocol):
    """One step of the retention tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionTier, value: float) -> float: ...


@dataclass
class PercentRetentionTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionTierQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RetentionTier, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapRetentionTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RetentionTierEngine:
    """Runs the retention tier steps in order and keeps a trace of each."""

    steps: list[RetentionTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionTier) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_tier_engine() -> RetentionTierEngine:
    return RetentionTierEngine(
        steps=[PercentRetentionTierAdjuster(percent=16.3), RetentionTierQuantityOffsetAdjuster(weight=1.33), CapRetentionTierAdjuster(cap=27130.0)],
        trace=[],
        floor=3.7,
        ceiling=70344.9,
    )


@dataclass
class RetentionTierManager:
    """Moves retention tiers through their life cycle and keeps a journal of what it did."""

    store: RetentionTierStore
    validator: RetentionTierValidator
    clock: Clock
    journal: list[str]
    engine: RetentionTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention tier {code} not found")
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


def new_retention_tier_manager(store: RetentionTierStore, clock: Clock) -> RetentionTierManager:
    return RetentionTierManager(
        store=store,
        validator=default_retention_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_tier_engine(),
    )


def retention_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59602.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59602.0:
            break
        spent += amount
        accepted += 1
    return accepted


def retention_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_retention_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
