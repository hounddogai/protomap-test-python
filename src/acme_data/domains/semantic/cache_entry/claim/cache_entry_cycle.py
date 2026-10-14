"""Cache entry cycles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CacheEntryCycleStatus(StrEnum):
    """Where a cache entry cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryCycle:
    """A cache entry cycle. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    partition: str
    attempts: int
    reviewer: str
    freshness_hours: int
    rate: float
    schema_version: int
    source: str
    status: CacheEntryCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryCycleStatus) -> bool:
        match self.status:
            case CacheEntryCycleStatus.PLANNED:
                return next_ == CacheEntryCycleStatus.SCHEDULED or next_ == CacheEntryCycleStatus.COMPLETED
            case CacheEntryCycleStatus.SCHEDULED:
                match next_:
                    case CacheEntryCycleStatus.IN_PROGRESS | CacheEntryCycleStatus.CANCELLED:
                        return True
                return False
            case CacheEntryCycleStatus.IN_PROGRESS:
                match next_:
                    case CacheEntryCycleStatus.COMPLETED | CacheEntryCycleStatus.CANCELLED:
                        return True
                return False
            case CacheEntryCycleStatus.COMPLETED:
                match next_:
                    case CacheEntryCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(float(self.attempts) - float(self.freshness_hours), 2)

    def copy(self) -> CacheEntryCycle:
        return CacheEntryCycle(
            code=self.code,
            name=self.name,
            category=self.category,
            partition=self.partition,
            attempts=self.attempts,
            reviewer=self.reviewer,
            freshness_hours=self.freshness_hours,
            rate=self.rate,
            schema_version=self.schema_version,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cache_entry_cycle(code: str, name: str) -> CacheEntryCycle:
    """Starts a cache entry cycle in status planned."""
    return CacheEntryCycle(
        code=code,
        name=name,
        category="",
        partition="",
        attempts=0,
        reviewer="",
        freshness_hours=0,
        rate=0.0,
        schema_version=0,
        source="",
        status=CacheEntryCycleStatus.PLANNED,
    )


class CacheEntryCycleRule(Protocol):
    """A rule a cache entry cycle must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryCycle) -> list[str]: ...


@dataclass
class CacheEntryCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryCycle) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryCyclePartitionLengthRule:
    max_length: int

    def check(self, item: CacheEntryCycle) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryCycle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryCycleValidator:
    """Runs every rule of a cache entry cycle."""

    rules: list[CacheEntryCycleRule]

    def validate(self, item: CacheEntryCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_cycle_validator() -> CacheEntryCycleValidator:
    return CacheEntryCycleValidator(
        rules=[CacheEntryCycleRateRangeRule(min=5.5, max=2446.3), CacheEntryCyclePartitionLengthRule(max_length=32), CacheEntryCycleFreshnessHoursRangeRule(min=1000, max=3600)],
    )


class CacheEntryCycleStore(Protocol):
    """Keeps cache entry cycles by code."""

    def find(self, code: str) -> CacheEntryCycle | None: ...

    def save(self, item: CacheEntryCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryCycle]: ...


@dataclass
class MemoryCacheEntryCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryCycle]
    order: list[str]

    def find(self, code: str) -> CacheEntryCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryCycle) -> None:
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

    def list(self) -> list[CacheEntryCycle]:
        out: list[CacheEntryCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_cycle_store() -> CacheEntryCycleStore:
    return MemoryCacheEntryCycleStore(items={}, order=[])


@dataclass
class CachedCacheEntryCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryCycleStore
    entries: dict[str, CacheEntryCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryCycle]:
        return self.inner.list()


def new_cached_cache_entry_cycle_store(
    inner: MemoryCacheEntryCycleStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryCycleStore:
    return CachedCacheEntryCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryCycleQuery:
    """Selects cache entry cycles. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryCycle]) -> list[CacheEntryCycle]:
        matched: list[CacheEntryCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_cycles(store: CacheEntryCycleStore, query: CacheEntryCycleQuery) -> list[CacheEntryCycle]:
    return query.apply(store.list())


class CacheEntryCycleAdjuster(Protocol):
    """One step of the cache entry cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryCycle, value: float) -> float: ...


@dataclass
class MinimumCacheEntryCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCacheEntryCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryCacheEntryCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CacheEntryCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryCycleEngine:
    """Runs the cache entry cycle steps in order and keeps a trace of each."""

    steps: list[CacheEntryCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryCycle) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_cycle_engine() -> CacheEntryCycleEngine:
    return CacheEntryCycleEngine(
        steps=[MinimumCacheEntryCycleAdjuster(minimum=40.2), PercentCacheEntryCycleAdjuster(percent=-16.8), CategoryCacheEntryCycleAdjuster(factors={"retail": 1.23, "central": 0.88})],
        trace=[],
        floor=0.2,
        ceiling=75555.0,
    )


@dataclass
class CacheEntryCycleView:
    """How screens and exports show a cache entry cycle."""

    code: str
    name: str
    category: str
    partition: str
    attempts: str
    reviewer: str
    freshness_hours: str
    rate: str
    schema_version: str
    source: str
    status_label: str


def to_cache_entry_cycle_view(item: CacheEntryCycle) -> CacheEntryCycleView:
    return CacheEntryCycleView(
        code=truncate(item.code, 120),
        name=item.name,
        category=truncate(item.category, 80),
        partition=item.partition,
        attempts=str(item.attempts),
        reviewer=truncate(item.reviewer, 64),
        freshness_hours=str(item.freshness_hours),
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_cycle_views(items: list[CacheEntryCycle]) -> list[CacheEntryCycleView]:
    views: list[CacheEntryCycleView] = []
    for item in items:
        views.append(to_cache_entry_cycle_view(item))
    return views


def sum_cache_entry_cycle_view(view: CacheEntryCycleView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_rate = float(view.rate)
    return float(parsed_attempts) + float(parsed_freshness_hours) + parsed_rate


@dataclass
class CacheEntryCycleDesk:
    """Moves cache entry cycles through their life cycle and keeps a journal of what it did."""

    store: CacheEntryCycleStore
    validator: CacheEntryCycleValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry cycle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_cache_entry_cycle_desk(store: CacheEntryCycleStore, clock: Clock) -> CacheEntryCycleDesk:
    return CacheEntryCycleDesk(
        store=store,
        validator=default_cache_entry_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_cycle_engine(),
    )


def cache_entry_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_cache_entry_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_cache_entry_cycle_code(code: str) -> str:
    """Puts a cache entry cycle code in its canonical CEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEC-"):
        return clean
    return f"CEC-{clean.replace(' ', '-')}"
