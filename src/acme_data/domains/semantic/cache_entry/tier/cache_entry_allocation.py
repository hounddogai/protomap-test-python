"""Cache entry allocations: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.rollup.dimension_rollup import DimensionRollup
from acme_data.domains.semantic.dimension.rollup.dimension_target import classify_dimension_target
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryAllocationStatus(StrEnum):
    """Where a cache entry allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CacheEntryAllocation:
    """A cache entry allocation as the cache entry team keeps it."""

    code: str
    title: str
    ends_at: int
    watermark: int
    pinned: bool
    status: CacheEntryAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryAllocationStatus) -> bool:
        match self.status:
            case CacheEntryAllocationStatus.REQUESTED:
                match next_:
                    case CacheEntryAllocationStatus.REVOKED:
                        return True
                return False
            case CacheEntryAllocationStatus.GRANTED:
                match next_:
                    case CacheEntryAllocationStatus.REVOKED | CacheEntryAllocationStatus.EXPIRED:
                        return True
                return False
            case CacheEntryAllocationStatus.REVOKED:
                match next_:
                    case CacheEntryAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.ends_at) * float(self.watermark), 2)

    def copy(self) -> CacheEntryAllocation:
        return CacheEntryAllocation(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            watermark=self.watermark,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_allocation(code: str, title: str) -> CacheEntryAllocation:
    """Starts a cache entry allocation in status requested."""
    return CacheEntryAllocation(
        code=code,
        title=title,
        ends_at=0,
        watermark=0,
        pinned=False,
        status=CacheEntryAllocationStatus.REQUESTED,
    )


class CacheEntryAllocationRule(Protocol):
    """A rule a cache entry allocation must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryAllocation) -> list[str]: ...


@dataclass
class CacheEntryAllocationRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAllocationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryAllocation) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryAllocationCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryAllocation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryAllocationValidator:
    """Runs every rule of a cache entry allocation."""

    rules: list[CacheEntryAllocationRule]

    def validate(self, item: CacheEntryAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_allocation_validator() -> CacheEntryAllocationValidator:
    return CacheEntryAllocationValidator(
        rules=[CacheEntryAllocationRequiredCodeRule(message="cache entry allocation needs this field"), CacheEntryAllocationWatermarkRangeRule(min=16, max=3600), CacheEntryAllocationCodePrefixRule(prefix="REF"), CacheEntryAllocationEndsAtRangeRule(min=80, max=120)],
    )


class CacheEntryAllocationStore(Protocol):
    """Keeps cache entry allocations by code."""

    def find(self, code: str) -> CacheEntryAllocation | None: ...

    def save(self, item: CacheEntryAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryAllocation]: ...


@dataclass
class MemoryCacheEntryAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryAllocation]
    order: list[str]

    def find(self, code: str) -> CacheEntryAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryAllocation) -> None:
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

    def list(self) -> list[CacheEntryAllocation]:
        out: list[CacheEntryAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_allocation_store() -> CacheEntryAllocationStore:
    return MemoryCacheEntryAllocationStore(items={}, order=[])


@dataclass
class CachedCacheEntryAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryAllocationStore
    entries: dict[str, CacheEntryAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryAllocation]:
        return self.inner.list()


def new_cached_cache_entry_allocation_store(
    inner: MemoryCacheEntryAllocationStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryAllocationStore:
    return CachedCacheEntryAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryAllocationQuery:
    """Selects cache entry allocations. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryAllocation]) -> list[CacheEntryAllocation]:
        matched: list[CacheEntryAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_allocations(
    store: CacheEntryAllocationStore,
    query: CacheEntryAllocationQuery,
) -> list[CacheEntryAllocation]:
    return query.apply(store.list())


class CacheEntryAllocationStep(Protocol):
    """One step of the cache entry allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryAllocation, value: float) -> float: ...


@dataclass
class CacheEntryAllocationEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TitleCacheEntryAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCacheEntryAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCacheEntryAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCacheEntryAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCacheEntryAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryAllocationEngine:
    """Runs the cache entry allocation steps in order and keeps a trace of each."""

    steps: list[CacheEntryAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryAllocation) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_allocation_engine(flags: Registry) -> CacheEntryAllocationEngine:
    return CacheEntryAllocationEngine(
        steps=[CacheEntryAllocationEndsAtOffsetAdjuster(weight=0.85), TitleCacheEntryAllocationAdjuster(factors={"south": 1.15}), TieredCacheEntryAllocationAdjuster(bounds=[1976.0, 6803.0], rates=[0.89, 0.88]), FlaggedCacheEntryAllocationAdjuster(flags=flags, flag="cache-entry-allocation-batched", percent=0.6), MinimumCacheEntryAllocationAdjuster(minimum=44.7), CapCacheEntryAllocationAdjuster(cap=14638.0)],
        trace=[],
        floor=4.6,
        ceiling=96183.1,
    )


@dataclass
class CacheEntryAllocationReport:
    """Totals of cache entry allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_cache_entry_allocation_report(
    title: str,
    items: list[CacheEntryAllocation],
    clock: Clock,
) -> CacheEntryAllocationReport:
    groups: dict[str, list[CacheEntryAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return CacheEntryAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryAllocationWorkflow:
    """Moves cache entry allocations through their life cycle and keeps a journal of what it did."""

    store: CacheEntryAllocationStore
    validator: CacheEntryAllocationValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryAllocationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryAllocationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cache_entry_allocation_workflow(
    store: CacheEntryAllocationStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryAllocationWorkflow:
    return CacheEntryAllocationWorkflow(
        store=store,
        validator=default_cache_entry_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_allocation_engine(flags),
    )


def merge_cache_entry_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cache_entry_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85719.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85719.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cache_entry_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_dimension_rollups_for_allocation(items: list[DimensionRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_cache_entry_allocations_from_rollup(items: list[DimensionRollup]) -> list[CacheEntryAllocation]:
    out: list[CacheEntryAllocation] = []
    for item in items:
        derived = new_cache_entry_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_cache_entry_allocation(item: CacheEntryAllocation) -> str:
    return classify_dimension_target(item.effective_exposure())
