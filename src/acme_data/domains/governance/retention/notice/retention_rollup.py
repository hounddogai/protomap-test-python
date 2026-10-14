"""Retention rollups: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionRollupStatus(StrEnum):
    """Where a retention rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RetentionRollup:
    """The record of a retention rollup and its current status."""

    code: str
    title: str
    quantity: int
    capacity: int
    partition: str
    tags: list[str]
    discount: float
    status: RetentionRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RetentionRollupStatus) -> bool:
        match self.status:
            case RetentionRollupStatus.IDLE:
                match next_:
                    case RetentionRollupStatus.WARMING | RetentionRollupStatus.READY:
                        return True
                return False
            case RetentionRollupStatus.WARMING:
                match next_:
                    case RetentionRollupStatus.READY | RetentionRollupStatus.DRAINING:
                        return True
                return False
            case RetentionRollupStatus.READY:
                match next_:
                    case RetentionRollupStatus.STOPPED:
                        return True
                return False
            case RetentionRollupStatus.DRAINING:
                return next_ == RetentionRollupStatus.STOPPED
        return False

    def move_to(self, next_: RetentionRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.capacity) + self.discount, 2)

    def copy(self) -> RetentionRollup:
        return RetentionRollup(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            capacity=self.capacity,
            partition=self.partition,
            tags=self.tags,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_retention_rollup(code: str, title: str) -> RetentionRollup:
    """Starts a retention rollup in status idle."""
    return RetentionRollup(
        code=code,
        title=title,
        quantity=0,
        capacity=0,
        partition="",
        tags=[],
        discount=0.0,
        status=RetentionRollupStatus.IDLE,
    )


class RetentionRollupRule(Protocol):
    """A rule a retention rollup must pass. Check returns its problems, or none."""

    def check(self, item: RetentionRollup) -> list[str]: ...


@dataclass
class RetentionRollupDiscountRangeRule:
    min: float
    max: float

    def check(self, item: RetentionRollup) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionRollupCodeLengthRule:
    max_length: int

    def check(self, item: RetentionRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionRollupRequiredTitleRule:
    message: str

    def check(self, item: RetentionRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionRollupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RetentionRollup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RetentionRollupValidator:
    """Runs every rule of a retention rollup."""

    rules: list[RetentionRollupRule]

    def validate(self, item: RetentionRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_rollup_validator() -> RetentionRollupValidator:
    return RetentionRollupValidator(
        rules=[RetentionRollupDiscountRangeRule(min=5.1, max=2938.5), RetentionRollupCodeLengthRule(max_length=120), RetentionRollupRequiredTitleRule(message="retention rollup needs this field"), RetentionRollupTagsLimitRule(max_count=255, banned=["rolling", "lenient"])],
    )


class RetentionRollupStore(Protocol):
    """Keeps retention rollups by code."""

    def find(self, code: str) -> RetentionRollup | None: ...

    def save(self, item: RetentionRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionRollup]: ...


@dataclass
class MemoryRetentionRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionRollup]
    order: list[str]

    def find(self, code: str) -> RetentionRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionRollup) -> None:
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

    def list(self) -> list[RetentionRollup]:
        out: list[RetentionRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_rollup_store() -> RetentionRollupStore:
    return MemoryRetentionRollupStore(items={}, order=[])


@dataclass
class CachedRetentionRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionRollupStore
    entries: dict[str, RetentionRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionRollup]:
        return self.inner.list()


def new_cached_retention_rollup_store(
    inner: MemoryRetentionRollupStore,
    ttl: int,
    clock: Clock,
) -> RetentionRollupStore:
    return CachedRetentionRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionRollupQuery:
    """Selects retention rollups. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionRollup]) -> list[RetentionRollup]:
        matched: list[RetentionRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_rollups(store: RetentionRollupStore, query: RetentionRollupQuery) -> list[RetentionRollup]:
    return query.apply(store.list())


class RetentionRollupModifier(Protocol):
    """One step of the retention rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionRollup, value: float) -> float: ...


@dataclass
class PercentRetentionRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRetentionRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRetentionRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRetentionRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRetentionRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RetentionRollupEngine:
    """Runs the retention rollup steps in order and keeps a trace of each."""

    steps: list[RetentionRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionRollup) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_rollup_engine(flags: Registry) -> RetentionRollupEngine:
    return RetentionRollupEngine(
        steps=[PercentRetentionRollupAdjuster(percent=4.0), FlaggedRetentionRollupAdjuster(flags=flags, flag="retention-rollup-lenient", percent=4.0), MinimumRetentionRollupAdjuster(minimum=44.9), TieredRetentionRollupAdjuster(bounds=[4285.0, 7311.0, 8530.0], rates=[1.09, 0.84, 1.02]), RoundingRetentionRollupAdjuster(step=5.0)],
        trace=[],
        floor=1.7,
        ceiling=75495.7,
    )


@dataclass
class RetentionRollupManager:
    """Moves retention rollups through their life cycle and keeps a journal of what it did."""

    store: RetentionRollupStore
    validator: RetentionRollupValidator
    clock: Clock
    journal: list[str]
    engine: RetentionRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention rollup {code} not found")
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


def new_retention_rollup_manager(
    store: RetentionRollupStore,
    clock: Clock,
    flags: Registry,
) -> RetentionRollupManager:
    return RetentionRollupManager(
        store=store,
        validator=default_retention_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_rollup_engine(flags),
    )


def retention_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_retention_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65163.0:
            break
        spent += amount
        accepted += 1
    return accepted
