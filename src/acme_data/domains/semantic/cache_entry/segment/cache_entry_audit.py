"""Cache entry audits: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.summary.pending_query_plan_mapping import PendingQueryPlanMapping
from acme_data.domains.semantic.query_plan.summary.query_plan_summary import query_plan_summary_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryAuditStatus(StrEnum):
    """Where a cache entry audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CacheEntryAudit:
    """One cache entry audit, with what the planners need to act on it."""

    code: str
    name: str
    attributes: dict[str, str]
    created_at: int
    region: str
    contact_email: str
    status: CacheEntryAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryAuditStatus) -> bool:
        match self.status:
            case CacheEntryAuditStatus.OPEN:
                return next_ == CacheEntryAuditStatus.RESOLVED or next_ == CacheEntryAuditStatus.REOPENED
            case CacheEntryAuditStatus.IN_REVIEW:
                match next_:
                    case CacheEntryAuditStatus.ARCHIVED:
                        return True
                return False
            case CacheEntryAuditStatus.RESOLVED:
                match next_:
                    case CacheEntryAuditStatus.REOPENED | CacheEntryAuditStatus.ARCHIVED:
                        return True
                return False
            case CacheEntryAuditStatus.REOPENED:
                match next_:
                    case CacheEntryAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'cache entry audit'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> CacheEntryAudit:
        return CacheEntryAudit(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            created_at=self.created_at,
            region=self.region,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_cache_entry_audit(code: str, name: str) -> CacheEntryAudit:
    """Starts a cache entry audit in status open."""
    return CacheEntryAudit(
        code=code,
        name=name,
        attributes={},
        created_at=0,
        region="",
        contact_email="",
        status=CacheEntryAuditStatus.OPEN,
    )


class CacheEntryAuditStore(Protocol):
    """Keeps cache entry audits by code."""

    def find(self, code: str) -> CacheEntryAudit | None: ...

    def save(self, item: CacheEntryAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryAudit]: ...


@dataclass
class MemoryCacheEntryAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryAudit]
    order: list[str]

    def find(self, code: str) -> CacheEntryAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryAudit) -> None:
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

    def list(self) -> list[CacheEntryAudit]:
        out: list[CacheEntryAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_audit_store() -> CacheEntryAuditStore:
    return MemoryCacheEntryAuditStore(items={}, order=[])


@dataclass
class CachedCacheEntryAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryAuditStore
    entries: dict[str, CacheEntryAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryAudit]:
        return self.inner.list()


def new_cached_cache_entry_audit_store(
    inner: MemoryCacheEntryAuditStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryAuditStore:
    return CachedCacheEntryAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryAuditQuery:
    """Selects cache entry audits. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryAudit]) -> list[CacheEntryAudit]:
        matched: list[CacheEntryAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_audits(store: CacheEntryAuditStore, query: CacheEntryAuditQuery) -> list[CacheEntryAudit]:
    return query.apply(store.list())


class CacheEntryAuditModifier(Protocol):
    """One step of the cache entry audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryAudit, value: float) -> float: ...


@dataclass
class FlaggedCacheEntryAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryAuditCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RoundingCacheEntryAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCacheEntryAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCacheEntryAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCacheEntryAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CacheEntryAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CacheEntryAuditEngine:
    """Runs the cache entry audit steps in order and keeps a trace of each."""

    steps: list[CacheEntryAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CacheEntryAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cache_entry_audit_engine(flags: Registry) -> CacheEntryAuditEngine:
    return CacheEntryAuditEngine(
        steps=[FlaggedCacheEntryAuditAdjuster(flags=flags, flag="cache-entry-audit-global", percent=-0.5), CacheEntryAuditCreatedAtOffsetAdjuster(weight=0.15), RoundingCacheEntryAuditAdjuster(step=0.05), CapCacheEntryAuditAdjuster(cap=29812.0), MinimumCacheEntryAuditAdjuster(minimum=22.8), TieredCacheEntryAuditAdjuster(bounds=[2518.0, 2722.0, 8854.0, 9327.0], rates=[0.86, 0.85, 0.99, 1.09])],
        trace=[],
        floor=3.3,
        ceiling=62971.5,
    )


@dataclass
class CacheEntryAuditReport:
    """Totals of cache entry audits by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_cache_entry_audit_report(title: str, items: list[CacheEntryAudit], clock: Clock) -> CacheEntryAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CacheEntryAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cache_entry_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_cache_entry_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_audit(score: float) -> str:
    """Names the band a cache entry audit score falls in."""
    if score < 55.5:
        return "critical"
    if score < 95.3:
        return "watch"
    return "high"


def summarize_pending_query_plan_mappings_for_audit(items: list[PendingQueryPlanMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_cache_entry_audits_from_mapping(items: list[PendingQueryPlanMapping]) -> list[CacheEntryAudit]:
    out: list[CacheEntryAudit] = []
    for item in items:
        derived = new_cache_entry_audit(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_cache_entry_audit(item: CacheEntryAudit) -> float:
    return query_plan_summary_weight(5, True)
