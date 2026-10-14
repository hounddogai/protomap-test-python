"""Cache entry overrides: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryOverrideStatus(StrEnum):
    """Where a cache entry override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryOverride:
    """A cache entry override as the cache entry team keeps it."""

    code: str
    name: str
    job_id: str
    category: str
    approved: bool
    sample_rate: float
    status: CacheEntryOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryOverrideStatus) -> bool:
        match self.status:
            case CacheEntryOverrideStatus.PLANNED:
                return next_ == CacheEntryOverrideStatus.SCHEDULED or next_ == CacheEntryOverrideStatus.COMPLETED
            case CacheEntryOverrideStatus.SCHEDULED:
                match next_:
                    case CacheEntryOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case CacheEntryOverrideStatus.IN_PROGRESS:
                match next_:
                    case CacheEntryOverrideStatus.COMPLETED | CacheEntryOverrideStatus.CANCELLED:
                        return True
                return False
            case CacheEntryOverrideStatus.COMPLETED:
                return next_ == CacheEntryOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: CacheEntryOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry override'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> CacheEntryOverride:
        return CacheEntryOverride(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            category=self.category,
            approved=self.approved,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cache_entry_override(code: str, name: str) -> CacheEntryOverride:
    """Starts a cache entry override in status planned."""
    return CacheEntryOverride(
        code=code,
        name=name,
        job_id="",
        category="",
        approved=False,
        sample_rate=0.0,
        status=CacheEntryOverrideStatus.PLANNED,
    )


class CacheEntryOverrideRule(Protocol):
    """A rule a cache entry override must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryOverride) -> list[str]: ...


@dataclass
class CacheEntryOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: CacheEntryOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryOverrideRequiredJobIdRule:
    message: str

    def check(self, item: CacheEntryOverride) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryOverrideRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryOverrideSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryOverride) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryOverrideValidator:
    """Runs every rule of a cache entry override."""

    rules: list[CacheEntryOverrideRule]

    def validate(self, item: CacheEntryOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_override_validator() -> CacheEntryOverrideValidator:
    return CacheEntryOverrideValidator(
        rules=[CacheEntryOverrideCategoryLengthRule(max_length=3600), CacheEntryOverrideRequiredJobIdRule(message="cache entry override needs a value"), CacheEntryOverrideRequiredCodeRule(message="cache entry override needs a value"), CacheEntryOverrideSampleRateRangeRule(min=6.2, max=582.5)],
    )


class CacheEntryOverrideStore(Protocol):
    """Keeps cache entry overrides by code."""

    def find(self, code: str) -> CacheEntryOverride | None: ...

    def save(self, item: CacheEntryOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryOverride]: ...


@dataclass
class MemoryCacheEntryOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryOverride]
    order: list[str]

    def find(self, code: str) -> CacheEntryOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryOverride) -> None:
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

    def list(self) -> list[CacheEntryOverride]:
        out: list[CacheEntryOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_override_store() -> CacheEntryOverrideStore:
    return MemoryCacheEntryOverrideStore(items={}, order=[])


@dataclass
class CachedCacheEntryOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryOverrideStore
    entries: dict[str, CacheEntryOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryOverride]:
        return self.inner.list()


def new_cached_cache_entry_override_store(
    inner: MemoryCacheEntryOverrideStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryOverrideStore:
    return CachedCacheEntryOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryOverrideQuery:
    """Selects cache entry overrides. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryOverride]) -> list[CacheEntryOverride]:
        matched: list[CacheEntryOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_overrides(
    store: CacheEntryOverrideStore,
    query: CacheEntryOverrideQuery,
) -> list[CacheEntryOverride]:
    return query.apply(store.list())


class CacheEntryOverrideModifier(Protocol):
    """One step of the cache entry override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryOverride, value: float) -> float: ...


@dataclass
class MinimumCacheEntryOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryCacheEntryOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CacheEntryOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCacheEntryOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCacheEntryOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryOverrideSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: CacheEntryOverride, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CacheEntryOverrideEngine:
    """Runs the cache entry override steps in order and keeps a trace of each."""

    steps: list[CacheEntryOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntryOverride) -> float:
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

    def evaluate_all(self, items: list[CacheEntryOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_override_engine() -> CacheEntryOverrideEngine:
    return CacheEntryOverrideEngine(
        steps=[MinimumCacheEntryOverrideAdjuster(minimum=18.3), CategoryCacheEntryOverrideAdjuster(factors={"south": 1.27, "east": 0.88}), TieredCacheEntryOverrideAdjuster(bounds=[4785.0, 8856.0], rates=[1.18, 0.95]), CapCacheEntryOverrideAdjuster(cap=25383.0), CacheEntryOverrideSampleRateOffsetAdjuster(weight=1.75)],
        trace=[],
        floor=5.0,
        ceiling=3300.6,
    )


@dataclass
class CacheEntryOverrideReport:
    """Totals of cache entry overrides by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_cache_entry_override_report(
    title: str,
    items: list[CacheEntryOverride],
    clock: Clock,
) -> CacheEntryOverrideReport:
    groups: dict[str, list[CacheEntryOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CacheEntryOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryOverrideWorkflow:
    """Moves cache entry overrides through their life cycle and keeps a journal of what it did."""

    store: CacheEntryOverrideStore
    validator: CacheEntryOverrideValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry override {code} not found")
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


def new_cache_entry_override_workflow(store: CacheEntryOverrideStore, clock: Clock) -> CacheEntryOverrideWorkflow:
    return CacheEntryOverrideWorkflow(
        store=store,
        validator=default_cache_entry_override_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_override_engine(),
    )


def cache_entry_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47125.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47125.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_cache_entry_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
