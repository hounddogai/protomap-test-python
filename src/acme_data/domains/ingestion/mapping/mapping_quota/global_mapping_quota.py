"""Global mapping quotas: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalMappingQuotaStatus(StrEnum):
    """Where a global mapping quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalMappingQuota:
    """The record of a global mapping quota and its current status."""

    code: str
    name: str
    feature_name: str
    weight: float
    maximum: float
    quantity: int
    starts_at: int
    ceiling: float
    status: GlobalMappingQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingQuotaStatus) -> bool:
        match self.status:
            case GlobalMappingQuotaStatus.PLANNED:
                return next_ == GlobalMappingQuotaStatus.IN_PROGRESS
            case GlobalMappingQuotaStatus.SCHEDULED:
                match next_:
                    case GlobalMappingQuotaStatus.IN_PROGRESS | GlobalMappingQuotaStatus.CANCELLED:
                        return True
                return False
            case GlobalMappingQuotaStatus.IN_PROGRESS:
                return next_ == GlobalMappingQuotaStatus.CANCELLED
            case GlobalMappingQuotaStatus.COMPLETED:
                return next_ == GlobalMappingQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalMappingQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.starts_at) - self.weight, 2)

    def copy(self) -> GlobalMappingQuota:
        return GlobalMappingQuota(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            weight=self.weight,
            maximum=self.maximum,
            quantity=self.quantity,
            starts_at=self.starts_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_mapping_quota(code: str, name: str) -> GlobalMappingQuota:
    """Starts a global mapping quota in status planned."""
    return GlobalMappingQuota(
        code=code,
        name=name,
        feature_name="",
        weight=0.0,
        maximum=0.0,
        quantity=0,
        starts_at=0,
        ceiling=0.0,
        status=GlobalMappingQuotaStatus.PLANNED,
    )


class GlobalMappingQuotaStore(Protocol):
    """Keeps global mapping quotas by code."""

    def find(self, code: str) -> GlobalMappingQuota | None: ...

    def save(self, item: GlobalMappingQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMappingQuota]: ...


@dataclass
class MemoryGlobalMappingQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMappingQuota]
    order: list[str]

    def find(self, code: str) -> GlobalMappingQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMappingQuota) -> None:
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

    def list(self) -> list[GlobalMappingQuota]:
        out: list[GlobalMappingQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_mapping_quota_store() -> GlobalMappingQuotaStore:
    return MemoryGlobalMappingQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalMappingQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMappingQuotaStore
    entries: dict[str, GlobalMappingQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMappingQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMappingQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMappingQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMappingQuota]:
        return self.inner.list()


def new_cached_global_mapping_quota_store(
    inner: MemoryGlobalMappingQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalMappingQuotaStore:
    return CachedGlobalMappingQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMappingQuotaQuery:
    """Selects global mapping quotas. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMappingQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMappingQuota]) -> list[GlobalMappingQuota]:
        matched: list[GlobalMappingQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_mapping_quotas(
    store: GlobalMappingQuotaStore,
    query: GlobalMappingQuotaQuery,
) -> list[GlobalMappingQuota]:
    return query.apply(store.list())


@dataclass
class GlobalMappingQuotaReport:
    """Totals of global mapping quotas by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_global_mapping_quota_report(
    title: str,
    items: list[GlobalMappingQuota],
    clock: Clock,
) -> GlobalMappingQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalMappingQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_mapping_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-mapping-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_mapping_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_global_mapping_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_mapping_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
