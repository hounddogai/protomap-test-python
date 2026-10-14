"""Cache entry quotas: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.batch.cache_entry_group import CacheEntryGroup, cache_entry_group_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CacheEntryQuotaStatus(StrEnum):
    """Where a cache entry quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CacheEntryQuota:
    """The record of a cache entry quota and its current status."""

    code: str
    title: str
    budget: float
    weight: float
    source: str
    ends_at: int
    amount: float
    capacity: int
    timezone: str
    schema_version: int
    ceiling: float
    status: CacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CacheEntryQuotaStatus) -> bool:
        match self.status:
            case CacheEntryQuotaStatus.PROPOSED:
                return next_ == CacheEntryQuotaStatus.WITHDRAWN
            case CacheEntryQuotaStatus.APPROVED:
                match next_:
                    case CacheEntryQuotaStatus.REJECTED:
                        return True
                return False
            case CacheEntryQuotaStatus.REJECTED:
                match next_:
                    case CacheEntryQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'cache entry quota'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.ceiling * float(self.schema_version), 2)

    def copy(self) -> CacheEntryQuota:
        return CacheEntryQuota(
            code=self.code,
            title=self.title,
            budget=self.budget,
            weight=self.weight,
            source=self.source,
            ends_at=self.ends_at,
            amount=self.amount,
            capacity=self.capacity,
            timezone=self.timezone,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cache_entry_quota(code: str, title: str) -> CacheEntryQuota:
    """Starts a cache entry quota in status proposed."""
    return CacheEntryQuota(
        code=code,
        title=title,
        budget=0.0,
        weight=0.0,
        source="",
        ends_at=0,
        amount=0.0,
        capacity=0,
        timezone="",
        schema_version=0,
        ceiling=0.0,
        status=CacheEntryQuotaStatus.PROPOSED,
    )


class CacheEntryQuotaRule(Protocol):
    """A rule a cache entry quota must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryQuota) -> list[str]: ...


@dataclass
class CacheEntryQuotaWeightRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryQuota) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryQuotaAmountRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryQuota) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryQuotaSourceLengthRule:
    max_length: int

    def check(self, item: CacheEntryQuota) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryQuotaValidator:
    """Runs every rule of a cache entry quota."""

    rules: list[CacheEntryQuotaRule]

    def validate(self, item: CacheEntryQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_quota_validator() -> CacheEntryQuotaValidator:
    return CacheEntryQuotaValidator(
        rules=[CacheEntryQuotaWeightRangeRule(min=1.3, max=4771.4), CacheEntryQuotaAmountRangeRule(min=8.7, max=260.2), CacheEntryQuotaSourceLengthRule(max_length=255)],
    )


class CacheEntryQuotaStore(Protocol):
    """Keeps cache entry quotas by code."""

    def find(self, code: str) -> CacheEntryQuota | None: ...

    def save(self, item: CacheEntryQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryQuota]: ...


@dataclass
class MemoryCacheEntryQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryQuota]
    order: list[str]

    def find(self, code: str) -> CacheEntryQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryQuota) -> None:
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

    def list(self) -> list[CacheEntryQuota]:
        out: list[CacheEntryQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_quota_store() -> CacheEntryQuotaStore:
    return MemoryCacheEntryQuotaStore(items={}, order=[])


@dataclass
class CachedCacheEntryQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryQuotaStore
    entries: dict[str, CacheEntryQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryQuota]:
        return self.inner.list()


def new_cached_cache_entry_quota_store(
    inner: MemoryCacheEntryQuotaStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryQuotaStore:
    return CachedCacheEntryQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryQuotaQuery:
    """Selects cache entry quotas. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryQuota]) -> list[CacheEntryQuota]:
        matched: list[CacheEntryQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_quotas(store: CacheEntryQuotaStore, query: CacheEntryQuotaQuery) -> list[CacheEntryQuota]:
    return query.apply(store.list())


class CacheEntryQuotaAdjuster(Protocol):
    """One step of the cache entry quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryQuota, value: float) -> float: ...


@dataclass
class CapCacheEntryQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCacheEntryQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCacheEntryQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceCacheEntryQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CacheEntryQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryQuotaEngine:
    """Runs the cache entry quota steps in order and keeps a trace of each."""

    steps: list[CacheEntryQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryQuota) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_quota_engine() -> CacheEntryQuotaEngine:
    return CacheEntryQuotaEngine(
        steps=[CapCacheEntryQuotaAdjuster(cap=28270.0), MinimumCacheEntryQuotaAdjuster(minimum=30.3), RoundingCacheEntryQuotaAdjuster(step=0.5), SourceCacheEntryQuotaAdjuster(factors={"central": 1.08})],
        trace=[],
        floor=2.8,
        ceiling=51055.8,
    )


@dataclass
class CacheEntryQuotaDesk:
    """Moves cache entry quotas through their life cycle and keeps a journal of what it did."""

    store: CacheEntryQuotaStore
    validator: CacheEntryQuotaValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_cache_entry_quota_desk(store: CacheEntryQuotaStore, clock: Clock) -> CacheEntryQuotaDesk:
    return CacheEntryQuotaDesk(
        store=store,
        validator=default_cache_entry_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_quota_engine(),
    )


def cache_entry_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_cache_entry_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cache_entry_groups_for_quota(items: list[CacheEntryGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cache_entry_quotas_from_group(items: list[CacheEntryGroup]) -> list[CacheEntryQuota]:
    out: list[CacheEntryQuota] = []
    for item in items:
        derived = new_cache_entry_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_cache_entry_quota(item: CacheEntryQuota) -> float:
    return cache_entry_group_weight(2, True)
