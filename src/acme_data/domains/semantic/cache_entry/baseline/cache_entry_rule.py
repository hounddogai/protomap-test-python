"""Cache entry rules: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.reservation.query_plan_milestone import (
    normalize_query_plan_milestone_code,
)
from acme_data.domains.semantic.query_plan.reservation.query_plan_snapshot import QueryPlanSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CacheEntryRuleStatus(StrEnum):
    """Where a cache entry rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CacheEntryRule:
    """A cache entry rule as the cache entry team keeps it."""

    code: str
    title: str
    freshness_hours: int
    threshold: float
    window_days: int
    country: str
    status: CacheEntryRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryRuleStatus) -> bool:
        match self.status:
            case CacheEntryRuleStatus.NEW:
                return next_ == CacheEntryRuleStatus.QUEUED or next_ == CacheEntryRuleStatus.FAILED
            case CacheEntryRuleStatus.QUEUED:
                match next_:
                    case CacheEntryRuleStatus.DONE | CacheEntryRuleStatus.FAILED:
                        return True
                return False
            case CacheEntryRuleStatus.RUNNING:
                return next_ == CacheEntryRuleStatus.DONE or next_ == CacheEntryRuleStatus.FAILED
            case CacheEntryRuleStatus.DONE:
                return next_ == CacheEntryRuleStatus.FAILED
        return False

    def move_to(self, next_: CacheEntryRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.window_days) - self.threshold, 2)

    def copy(self) -> CacheEntryRule:
        return CacheEntryRule(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            window_days=self.window_days,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_rule(code: str, title: str) -> CacheEntryRule:
    """Starts a cache entry rule in status new."""
    return CacheEntryRule(
        code=code,
        title=title,
        freshness_hours=0,
        threshold=0.0,
        window_days=0,
        country="",
        status=CacheEntryRuleStatus.NEW,
    )


class CacheEntryRuleStore(Protocol):
    """Keeps cache entry rules by code."""

    def find(self, code: str) -> CacheEntryRule | None: ...

    def save(self, item: CacheEntryRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryRule]: ...


@dataclass
class MemoryCacheEntryRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryRule]
    order: list[str]

    def find(self, code: str) -> CacheEntryRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryRule) -> None:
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

    def list(self) -> list[CacheEntryRule]:
        out: list[CacheEntryRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_rule_store() -> CacheEntryRuleStore:
    return MemoryCacheEntryRuleStore(items={}, order=[])


@dataclass
class CachedCacheEntryRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryRuleStore
    entries: dict[str, CacheEntryRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryRule]:
        return self.inner.list()


def new_cached_cache_entry_rule_store(
    inner: MemoryCacheEntryRuleStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryRuleStore:
    return CachedCacheEntryRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryRuleQuery:
    """Selects cache entry rules. Empty fields match all."""

    country: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryRule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryRule]) -> list[CacheEntryRule]:
        matched: list[CacheEntryRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_rules(store: CacheEntryRuleStore, query: CacheEntryRuleQuery) -> list[CacheEntryRule]:
    return query.apply(store.list())


class CacheEntryRuleFactor(Protocol):
    """One step of the cache entry rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryRule, value: float) -> float: ...


@dataclass
class RoundingCacheEntryRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryCacheEntryRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCacheEntryRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCacheEntryRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntryRuleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class PercentCacheEntryRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryRuleEngine:
    """Runs the cache entry rule steps in order and keeps a trace of each."""

    steps: list[CacheEntryRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryRule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_rule_engine(flags: Registry) -> CacheEntryRuleEngine:
    return CacheEntryRuleEngine(
        steps=[RoundingCacheEntryRuleAdjuster(step=0.5), CountryCacheEntryRuleAdjuster(factors={"south": 0.73, "retail": 0.88}), FlaggedCacheEntryRuleAdjuster(flags=flags, flag="cache-entry-rule-tiered", percent=5.8), TieredCacheEntryRuleAdjuster(bounds=[3048.0, 5136.0, 8229.0], rates=[0.82, 1.04, 1.12]), CacheEntryRuleThresholdOffsetAdjuster(weight=0.04), PercentCacheEntryRuleAdjuster(percent=-9.7)],
        trace=[],
        floor=1.9,
        ceiling=47615.7,
    )


def probe_cache_entry_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cache_entry_rule_code(code: str) -> str:
    """Puts a cache entry rule code in its canonical CER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CER-"):
        return clean
    return f"CER-{clean.replace(' ', '-')}"


def summarize_query_plan_snapshots_for_rule(items: list[QueryPlanSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_cache_entry_rules_from_snapshot(items: list[QueryPlanSnapshot]) -> list[CacheEntryRule]:
    out: list[CacheEntryRule] = []
    for item in items:
        derived = new_cache_entry_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_cache_entry_rule(item: CacheEntryRule) -> str:
    return normalize_query_plan_milestone_code(item.code)
