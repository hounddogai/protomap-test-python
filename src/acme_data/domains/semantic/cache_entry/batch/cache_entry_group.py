"""Cache entry groups: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.threshold.cache_entry_threshold import (
    CacheEntryThreshold,
    classify_cache_entry_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CacheEntryGroupStatus(StrEnum):
    """Where a cache entry group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntryGroup:
    """A cache entry group as the cache entry team keeps it."""

    code: str
    title: str
    checksum: str
    category: str
    duration_minutes: int
    contact_email: str
    external_ref: str
    archived: bool
    country: str
    status: CacheEntryGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryGroupStatus) -> bool:
        match self.status:
            case CacheEntryGroupStatus.IDLE:
                return next_ == CacheEntryGroupStatus.WARMING or next_ == CacheEntryGroupStatus.READY
            case CacheEntryGroupStatus.WARMING:
                return next_ == CacheEntryGroupStatus.READY or next_ == CacheEntryGroupStatus.STOPPED
            case CacheEntryGroupStatus.READY:
                match next_:
                    case CacheEntryGroupStatus.DRAINING:
                        return True
                return False
            case CacheEntryGroupStatus.DRAINING:
                return next_ == CacheEntryGroupStatus.STOPPED
        return False

    def move_to(self, next_: CacheEntryGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry group'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> CacheEntryGroup:
        return CacheEntryGroup(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            category=self.category,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            external_ref=self.external_ref,
            archived=self.archived,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cache_entry_group(code: str, title: str) -> CacheEntryGroup:
    """Starts a cache entry group in status idle."""
    return CacheEntryGroup(
        code=code,
        title=title,
        checksum="",
        category="",
        duration_minutes=0,
        contact_email="",
        external_ref="",
        archived=False,
        country="",
        status=CacheEntryGroupStatus.IDLE,
    )


class CacheEntryGroupRule(Protocol):
    """A rule a cache entry group must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryGroup) -> list[str]: ...


@dataclass
class CacheEntryGroupRequiredTitleRule:
    message: str

    def check(self, item: CacheEntryGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryGroupRequiredCategoryRule:
    message: str

    def check(self, item: CacheEntryGroup) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryGroupCategoryLengthRule:
    max_length: int

    def check(self, item: CacheEntryGroup) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryGroupTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntryGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryGroupArchivedGuardRule:
    limit: int

    def check(self, item: CacheEntryGroup) -> list[str]:
        if item.archived and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while archived"]
        return []


@dataclass
class CacheEntryGroupValidator:
    """Runs every rule of a cache entry group."""

    rules: list[CacheEntryGroupRule]

    def validate(self, item: CacheEntryGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_group_validator() -> CacheEntryGroupValidator:
    return CacheEntryGroupValidator(
        rules=[CacheEntryGroupRequiredTitleRule(message="cache entry group needs a value"), CacheEntryGroupRequiredCategoryRule(message="cache entry group needs this field"), CacheEntryGroupCategoryLengthRule(max_length=32), CacheEntryGroupTitleLengthRule(max_length=120), CacheEntryGroupArchivedGuardRule(limit=3600)],
    )


class CacheEntryGroupStore(Protocol):
    """Keeps cache entry groups by code."""

    def find(self, code: str) -> CacheEntryGroup | None: ...

    def save(self, item: CacheEntryGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryGroup]: ...


@dataclass
class MemoryCacheEntryGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryGroup]
    order: list[str]

    def find(self, code: str) -> CacheEntryGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryGroup) -> None:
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

    def list(self) -> list[CacheEntryGroup]:
        out: list[CacheEntryGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_group_store() -> CacheEntryGroupStore:
    return MemoryCacheEntryGroupStore(items={}, order=[])


@dataclass
class CachedCacheEntryGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryGroupStore
    entries: dict[str, CacheEntryGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryGroup]:
        return self.inner.list()


def new_cached_cache_entry_group_store(
    inner: MemoryCacheEntryGroupStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryGroupStore:
    return CachedCacheEntryGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryGroupQuery:
    """Selects cache entry groups. Empty fields match all."""

    category: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryGroup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryGroup]) -> list[CacheEntryGroup]:
        matched: list[CacheEntryGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_groups(store: CacheEntryGroupStore, query: CacheEntryGroupQuery) -> list[CacheEntryGroup]:
    return query.apply(store.list())


class CacheEntryGroupAdjuster(Protocol):
    """One step of the cache entry group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryGroup, value: float) -> float: ...


@dataclass
class FlaggedCacheEntryGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryGroupDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingCacheEntryGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumCacheEntryGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryCacheEntryGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CacheEntryGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryGroupEngine:
    """Runs the cache entry group steps in order and keeps a trace of each."""

    steps: list[CacheEntryGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_group_engine(flags: Registry) -> CacheEntryGroupEngine:
    return CacheEntryGroupEngine(
        steps=[FlaggedCacheEntryGroupAdjuster(flags=flags, flag="cache-entry-group-tiered", percent=-2.7), PercentCacheEntryGroupAdjuster(percent=13.7), CacheEntryGroupDurationMinutesOffsetAdjuster(weight=1.53), RoundingCacheEntryGroupAdjuster(step=0.05), MinimumCacheEntryGroupAdjuster(minimum=46.9), CategoryCacheEntryGroupAdjuster(factors={"north": 0.9, "online": 1.16})],
        trace=[],
        floor=4.9,
        ceiling=33365.1,
    )


@dataclass
class CacheEntryGroupManager:
    """Moves cache entry groups through their life cycle and keeps a journal of what it did."""

    store: CacheEntryGroupStore
    validator: CacheEntryGroupValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry group {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry group {code} not found")
        result = self.engine.compute(item)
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


def new_cache_entry_group_manager(
    store: CacheEntryGroupStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryGroupManager:
    return CacheEntryGroupManager(
        store=store,
        validator=default_cache_entry_group_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_group_engine(flags),
    )


def cache_entry_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_cache_entry_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_group(score: float) -> str:
    """Names the band a cache entry group score falls in."""
    if score < 36.0:
        return "watch"
    if score < 65.9:
        return "elevated"
    if score < 89.3:
        return "ok"
    return "high"


def cache_entry_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_cache_entry_thresholds_for_group(items: list[CacheEntryThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_cache_entry_groups_from_threshold(items: list[CacheEntryThreshold]) -> list[CacheEntryGroup]:
    out: list[CacheEntryGroup] = []
    for item in items:
        derived = new_cache_entry_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def compute_cache_entry_group(item: CacheEntryGroup) -> str:
    return classify_cache_entry_threshold(item.measured_value())
