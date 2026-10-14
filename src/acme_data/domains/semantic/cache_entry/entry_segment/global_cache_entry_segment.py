"""Global cache entry segments: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalCacheEntrySegmentStatus(StrEnum):
    """Where a global cache entry segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalCacheEntrySegment:
    """A global cache entry segment as the cache entry team keeps it."""

    code: str
    title: str
    schema_version: int
    attempts: int
    expires_at: int
    budget: float
    dataset_id: str
    model_id: str
    description: str
    capacity: int
    quantity: int
    status: GlobalCacheEntrySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCacheEntrySegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalCacheEntrySegmentStatus) -> bool:
        match self.status:
            case GlobalCacheEntrySegmentStatus.NEW:
                match next_:
                    case GlobalCacheEntrySegmentStatus.FAILED:
                        return True
                return False
            case GlobalCacheEntrySegmentStatus.QUEUED:
                match next_:
                    case GlobalCacheEntrySegmentStatus.RUNNING | GlobalCacheEntrySegmentStatus.DONE:
                        return True
                return False
            case GlobalCacheEntrySegmentStatus.RUNNING:
                match next_:
                    case GlobalCacheEntrySegmentStatus.DONE | GlobalCacheEntrySegmentStatus.FAILED:
                        return True
                return False
            case GlobalCacheEntrySegmentStatus.DONE:
                match next_:
                    case GlobalCacheEntrySegmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCacheEntrySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cache entry segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.quantity) + self.budget, 2)

    def copy(self) -> GlobalCacheEntrySegment:
        return GlobalCacheEntrySegment(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            attempts=self.attempts,
            expires_at=self.expires_at,
            budget=self.budget,
            dataset_id=self.dataset_id,
            model_id=self.model_id,
            description=self.description,
            capacity=self.capacity,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_cache_entry_segment(code: str, title: str) -> GlobalCacheEntrySegment:
    """Starts a global cache entry segment in status new."""
    return GlobalCacheEntrySegment(
        code=code,
        title=title,
        schema_version=0,
        attempts=0,
        expires_at=0,
        budget=0.0,
        dataset_id="",
        model_id="",
        description="",
        capacity=0,
        quantity=0,
        status=GlobalCacheEntrySegmentStatus.NEW,
    )


class GlobalCacheEntrySegmentRule(Protocol):
    """A rule a global cache entry segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCacheEntrySegment) -> list[str]: ...


@dataclass
class GlobalCacheEntrySegmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCacheEntrySegment) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class GlobalCacheEntrySegmentRequiredTitleRule:
    message: str

    def check(self, item: GlobalCacheEntrySegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntrySegmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalCacheEntrySegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalCacheEntrySegmentRequiredCodeRule:
    message: str

    def check(self, item: GlobalCacheEntrySegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntrySegmentAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: GlobalCacheEntrySegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is duplicated"]
        return []


@dataclass
class GlobalCacheEntrySegmentValidator:
    """Runs every rule of a global cache entry segment."""

    rules: list[GlobalCacheEntrySegmentRule]

    def validate(self, item: GlobalCacheEntrySegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCacheEntrySegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCacheEntrySegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cache_entry_segment_validator() -> GlobalCacheEntrySegmentValidator:
    return GlobalCacheEntrySegmentValidator(
        rules=[GlobalCacheEntrySegmentSchemaVersionRangeRule(min=80, max=3600), GlobalCacheEntrySegmentRequiredTitleRule(message="global cache entry segment needs an entry"), GlobalCacheEntrySegmentCodePrefixRule(prefix="ACM"), GlobalCacheEntrySegmentRequiredCodeRule(message="global cache entry segment needs an entry"), GlobalCacheEntrySegmentAllowedDescriptionRule(allowed=["lenient", "regional", "global"])],
    )


class GlobalCacheEntrySegmentStore(Protocol):
    """Keeps global cache entry segments by code."""

    def find(self, code: str) -> GlobalCacheEntrySegment | None: ...

    def save(self, item: GlobalCacheEntrySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCacheEntrySegment]: ...


@dataclass
class MemoryGlobalCacheEntrySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCacheEntrySegment]
    order: list[str]

    def find(self, code: str) -> GlobalCacheEntrySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCacheEntrySegment) -> None:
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

    def list(self) -> list[GlobalCacheEntrySegment]:
        out: list[GlobalCacheEntrySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cache_entry_segment_store() -> GlobalCacheEntrySegmentStore:
    return MemoryGlobalCacheEntrySegmentStore(items={}, order=[])


@dataclass
class CachedGlobalCacheEntrySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCacheEntrySegmentStore
    entries: dict[str, GlobalCacheEntrySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCacheEntrySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCacheEntrySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCacheEntrySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCacheEntrySegment]:
        return self.inner.list()


def new_cached_global_cache_entry_segment_store(
    inner: MemoryGlobalCacheEntrySegmentStore,
    ttl: int,
    clock: Clock,
) -> GlobalCacheEntrySegmentStore:
    return CachedGlobalCacheEntrySegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCacheEntrySegmentQuery:
    """Selects global cache entry segments. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCacheEntrySegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCacheEntrySegment]) -> list[GlobalCacheEntrySegment]:
        matched: list[GlobalCacheEntrySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cache_entry_segments(
    store: GlobalCacheEntrySegmentStore,
    query: GlobalCacheEntrySegmentQuery,
) -> list[GlobalCacheEntrySegment]:
    return query.apply(store.list())


class GlobalCacheEntrySegmentStep(Protocol):
    """One step of the global cache entry segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float: ...


@dataclass
class TitleGlobalCacheEntrySegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalCacheEntrySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalCacheEntrySegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalCacheEntrySegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalCacheEntrySegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCacheEntrySegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCacheEntrySegmentEngine:
    """Runs the global cache entry segment steps in order and keeps a trace of each."""

    steps: list[GlobalCacheEntrySegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalCacheEntrySegment) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCacheEntrySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_cache_entry_segment_engine(flags: Registry) -> GlobalCacheEntrySegmentEngine:
    return GlobalCacheEntrySegmentEngine(
        steps=[TitleGlobalCacheEntrySegmentAdjuster(factors={"central": 0.76, "east": 0.95, "online": 0.87}), RoundingGlobalCacheEntrySegmentAdjuster(step=0.05), TieredGlobalCacheEntrySegmentAdjuster(bounds=[3159.0, 4484.0, 6177.0, 9285.0], rates=[1.09, 1.11, 1.08, 0.94]), FlaggedGlobalCacheEntrySegmentAdjuster(flags=flags, flag="global-cache-entry-segment-rolling", percent=3.5), PercentGlobalCacheEntrySegmentAdjuster(percent=-14.5)],
        trace=[],
        floor=4.1,
        ceiling=85353.1,
    )


@dataclass
class GlobalCacheEntrySegmentView:
    """How screens and exports show a global cache entry segment."""

    code: str
    title: str
    schema_version: str
    attempts: str
    expires_at_text: str
    budget: str
    dataset_id: str
    model_id_text: str
    description_text: str
    capacity: str
    quantity: str
    status_label: str


def to_global_cache_entry_segment_view(item: GlobalCacheEntrySegment) -> GlobalCacheEntrySegmentView:
    return GlobalCacheEntrySegmentView(
        code=item.code,
        title=item.title,
        schema_version=str(item.schema_version),
        attempts=str(item.attempts),
        expires_at_text=str(item.expires_at),
        budget=format(item.budget, ".2f"),
        dataset_id=item.dataset_id,
        model_id_text=item.model_id,
        description_text=item.description,
        capacity=str(item.capacity),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_cache_entry_segment_views(items: list[GlobalCacheEntrySegment]) -> list[GlobalCacheEntrySegmentView]:
    views: list[GlobalCacheEntrySegmentView] = []
    for item in items:
        views.append(to_global_cache_entry_segment_view(item))
    return views


def sum_global_cache_entry_segment_view(view: GlobalCacheEntrySegmentView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_attempts = int(view.attempts)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_schema_version) + float(parsed_attempts) + float(parsed_expires_at)


def global_cache_entry_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def global_cache_entry_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85436.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85436.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_cache_entry_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cache-entry-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
