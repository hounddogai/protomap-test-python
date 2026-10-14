"""Schema tiers: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SchemaTierStatus(StrEnum):
    """Where a schema tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SchemaTier:
    """One schema tier, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    created_at: int
    ends_at: int
    status: SchemaTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SchemaTierStatus) -> bool:
        match self.status:
            case SchemaTierStatus.NEW:
                return next_ == SchemaTierStatus.QUEUED or next_ == SchemaTierStatus.RUNNING
            case SchemaTierStatus.QUEUED:
                return next_ == SchemaTierStatus.DONE
            case SchemaTierStatus.RUNNING:
                return next_ == SchemaTierStatus.DONE or next_ == SchemaTierStatus.FAILED
            case SchemaTierStatus.DONE:
                return next_ == SchemaTierStatus.FAILED
        return False

    def move_to(self, next_: SchemaTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'schema tier'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.ends_at) - self.accuracy, 2)

    def copy(self) -> SchemaTier:
        return SchemaTier(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            created_at=self.created_at,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_tier(code: str, name: str) -> SchemaTier:
    """Starts a schema tier in status new."""
    return SchemaTier(code=code, name=name, accuracy=0.0, created_at=0, ends_at=0, status=SchemaTierStatus.NEW)


class SchemaTierRule(Protocol):
    """A rule a schema tier must pass. Check returns its problems, or none."""

    def check(self, item: SchemaTier) -> list[str]: ...


@dataclass
class SchemaTierAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SchemaTier) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SchemaTierNameLengthRule:
    max_length: int

    def check(self, item: SchemaTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaTierCodePrefixRule:
    prefix: str

    def check(self, item: SchemaTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaTierValidator:
    """Runs every rule of a schema tier."""

    rules: list[SchemaTierRule]

    def validate(self, item: SchemaTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_tier_validator() -> SchemaTierValidator:
    return SchemaTierValidator(
        rules=[SchemaTierAccuracyRangeRule(min=9.2, max=4941.2), SchemaTierNameLengthRule(max_length=16), SchemaTierCodePrefixRule(prefix="X")],
    )


class SchemaTierStore(Protocol):
    """Keeps schema tiers by code."""

    def find(self, code: str) -> SchemaTier | None: ...

    def save(self, item: SchemaTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaTier]: ...


@dataclass
class MemorySchemaTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaTier]
    order: list[str]

    def find(self, code: str) -> SchemaTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaTier) -> None:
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

    def list(self) -> list[SchemaTier]:
        out: list[SchemaTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_tier_store() -> SchemaTierStore:
    return MemorySchemaTierStore(items={}, order=[])


@dataclass
class CachedSchemaTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaTierStore
    entries: dict[str, SchemaTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaTier]:
        return self.inner.list()


def new_cached_schema_tier_store(inner: MemorySchemaTierStore, ttl: int, clock: Clock) -> SchemaTierStore:
    return CachedSchemaTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaTierQuery:
    """Selects schema tiers. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaTier]) -> list[SchemaTier]:
        matched: list[SchemaTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_tiers(store: SchemaTierStore, query: SchemaTierQuery) -> list[SchemaTier]:
    return query.apply(store.list())


class SchemaTierModifier(Protocol):
    """One step of the schema tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaTier, value: float) -> float: ...


@dataclass
class TieredSchemaTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaTierCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SchemaTier, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentSchemaTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSchemaTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSchemaTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameSchemaTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SchemaTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaTierEngine:
    """Runs the schema tier steps in order and keeps a trace of each."""

    steps: list[SchemaTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SchemaTier) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SchemaTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schema_tier_engine() -> SchemaTierEngine:
    return SchemaTierEngine(
        steps=[TieredSchemaTierAdjuster(bounds=[5059.0, 5314.0, 7113.0], rates=[1.13, 0.9, 0.8]), SchemaTierCreatedAtOffsetAdjuster(weight=1.95), PercentSchemaTierAdjuster(percent=1.0), CapSchemaTierAdjuster(cap=17651.0), MinimumSchemaTierAdjuster(minimum=23.2), NameSchemaTierAdjuster(factors={"south": 1.11})],
        trace=[],
        floor=1.8,
        ceiling=43355.9,
    )


def normalize_schema_tier_code(code: str) -> str:
    """Puts a schema tier code in its canonical ST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ST-"):
        return clean
    return f"ST-{clean.replace(' ', '-')}"


def classify_schema_tier(score: float) -> str:
    """Names the band a schema tier score falls in."""
    if score < 14.8:
        return "elevated"
    if score < 62.5:
        return "critical"
    if score < 64.1:
        return "low"
    return "ok"


def schema_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23812.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23812.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schema_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
