"""Scheduled cache entry audits: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledCacheEntryAuditStatus(StrEnum):
    """Where a scheduled cache entry audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledCacheEntryAudit:
    """The record of a scheduled cache entry audit and its current status."""

    code: str
    name: str
    reviewer: str
    sequence: int
    priority: int
    cost: float
    country: str
    status: ScheduledCacheEntryAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCacheEntryAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCacheEntryAuditStatus) -> bool:
        match self.status:
            case ScheduledCacheEntryAuditStatus.REQUESTED:
                match next_:
                    case ScheduledCacheEntryAuditStatus.EXPIRED:
                        return True
                return False
            case ScheduledCacheEntryAuditStatus.GRANTED:
                return next_ == ScheduledCacheEntryAuditStatus.REVOKED
            case ScheduledCacheEntryAuditStatus.REVOKED:
                match next_:
                    case ScheduledCacheEntryAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCacheEntryAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cache entry audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) - self.cost, 2)

    def copy(self) -> ScheduledCacheEntryAudit:
        return ScheduledCacheEntryAudit(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sequence=self.sequence,
            priority=self.priority,
            cost=self.cost,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_cache_entry_audit(code: str, name: str) -> ScheduledCacheEntryAudit:
    """Starts a scheduled cache entry audit in status requested."""
    return ScheduledCacheEntryAudit(
        code=code,
        name=name,
        reviewer="",
        sequence=0,
        priority=0,
        cost=0.0,
        country="",
        status=ScheduledCacheEntryAuditStatus.REQUESTED,
    )


class ScheduledCacheEntryAuditStore(Protocol):
    """Keeps scheduled cache entry audits by code."""

    def find(self, code: str) -> ScheduledCacheEntryAudit | None: ...

    def save(self, item: ScheduledCacheEntryAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCacheEntryAudit]: ...


@dataclass
class MemoryScheduledCacheEntryAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCacheEntryAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledCacheEntryAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCacheEntryAudit) -> None:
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

    def list(self) -> list[ScheduledCacheEntryAudit]:
        out: list[ScheduledCacheEntryAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cache_entry_audit_store() -> ScheduledCacheEntryAuditStore:
    return MemoryScheduledCacheEntryAuditStore(items={}, order=[])


@dataclass
class CachedScheduledCacheEntryAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCacheEntryAuditStore
    entries: dict[str, ScheduledCacheEntryAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCacheEntryAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCacheEntryAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCacheEntryAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCacheEntryAudit]:
        return self.inner.list()


def new_cached_scheduled_cache_entry_audit_store(
    inner: MemoryScheduledCacheEntryAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCacheEntryAuditStore:
    return CachedScheduledCacheEntryAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCacheEntryAuditQuery:
    """Selects scheduled cache entry audits. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCacheEntryAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCacheEntryAudit]) -> list[ScheduledCacheEntryAudit]:
        matched: list[ScheduledCacheEntryAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cache_entry_audits(
    store: ScheduledCacheEntryAuditStore,
    query: ScheduledCacheEntryAuditQuery,
) -> list[ScheduledCacheEntryAudit]:
    return query.apply(store.list())


class ScheduledCacheEntryAuditModifier(Protocol):
    """One step of the scheduled cache entry audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCacheEntryAudit, value: float) -> float: ...


@dataclass
class CountryScheduledCacheEntryAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ScheduledCacheEntryAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledCacheEntryAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCacheEntryAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledCacheEntryAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCacheEntryAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledCacheEntryAuditEngine:
    """Runs the scheduled cache entry audit steps in order and keeps a trace of each."""

    steps: list[ScheduledCacheEntryAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledCacheEntryAudit) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ScheduledCacheEntryAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_cache_entry_audit_engine() -> ScheduledCacheEntryAuditEngine:
    return ScheduledCacheEntryAuditEngine(
        steps=[CountryScheduledCacheEntryAuditAdjuster(factors={"north": 1.39, "west": 1.05, "retail": 0.73}), CapScheduledCacheEntryAuditAdjuster(cap=31172.0), RoundingScheduledCacheEntryAuditAdjuster(step=0.5)],
        trace=[],
        floor=4.4,
        ceiling=36073.8,
    )


@dataclass
class ScheduledCacheEntryAuditView:
    """How screens and exports show a scheduled cache entry audit."""

    code: str
    name_text: str
    reviewer: str
    sequence: str
    priority: str
    cost: str
    country: str
    status_label: str


def to_scheduled_cache_entry_audit_view(item: ScheduledCacheEntryAudit) -> ScheduledCacheEntryAuditView:
    return ScheduledCacheEntryAuditView(
        code=truncate(item.code, 80),
        name_text=item.name,
        reviewer=truncate(item.reviewer, 120),
        sequence=str(item.sequence),
        priority=str(item.priority),
        cost=format(item.cost, ".2f"),
        country=truncate(item.country, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cache_entry_audit_views(
    items: list[ScheduledCacheEntryAudit],
) -> list[ScheduledCacheEntryAuditView]:
    views: list[ScheduledCacheEntryAuditView] = []
    for item in items:
        views.append(to_scheduled_cache_entry_audit_view(item))
    return views


def sum_scheduled_cache_entry_audit_view(view: ScheduledCacheEntryAuditView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_priority = int(view.priority)
    parsed_cost = float(view.cost)
    return float(parsed_sequence) + float(parsed_priority) + parsed_cost


def scheduled_cache_entry_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_scheduled_cache_entry_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_cache_entry_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_scheduled_cache_entry_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cache-entry-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
