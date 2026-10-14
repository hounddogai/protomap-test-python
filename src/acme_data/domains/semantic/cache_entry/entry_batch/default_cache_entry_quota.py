"""Default cache entry quotas: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class DefaultCacheEntryQuotaStatus(StrEnum):
    """Where a default cache entry quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultCacheEntryQuota:
    """A default cache entry quota as the cache entry team keeps it."""

    code: str
    label: str
    discount: float
    starts_at: int
    channel: str
    active: bool
    grace_days: int
    timezone: str
    job_id: str
    ratio: float
    unit: str
    status: DefaultCacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCacheEntryQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultCacheEntryQuotaStatus) -> bool:
        match self.status:
            case DefaultCacheEntryQuotaStatus.OPEN:
                return next_ == DefaultCacheEntryQuotaStatus.RESOLVED
            case DefaultCacheEntryQuotaStatus.IN_REVIEW:
                match next_:
                    case DefaultCacheEntryQuotaStatus.REOPENED | DefaultCacheEntryQuotaStatus.ARCHIVED:
                        return True
                return False
            case DefaultCacheEntryQuotaStatus.RESOLVED:
                return next_ == DefaultCacheEntryQuotaStatus.REOPENED or next_ == DefaultCacheEntryQuotaStatus.ARCHIVED
            case DefaultCacheEntryQuotaStatus.REOPENED:
                match next_:
                    case DefaultCacheEntryQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultCacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(self.discount * float(self.grace_days), 2)

    def copy(self) -> DefaultCacheEntryQuota:
        return DefaultCacheEntryQuota(
            code=self.code,
            label=self.label,
            discount=self.discount,
            starts_at=self.starts_at,
            channel=self.channel,
            active=self.active,
            grace_days=self.grace_days,
            timezone=self.timezone,
            job_id=self.job_id,
            ratio=self.ratio,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_cache_entry_quota(code: str, label: str) -> DefaultCacheEntryQuota:
    """Starts a default cache entry quota in status open."""
    return DefaultCacheEntryQuota(
        code=code,
        label=label,
        discount=0.0,
        starts_at=0,
        channel="",
        active=False,
        grace_days=0,
        timezone="",
        job_id="",
        ratio=0.0,
        unit="",
        status=DefaultCacheEntryQuotaStatus.OPEN,
    )


class DefaultCacheEntryQuotaStore(Protocol):
    """Keeps default cache entry quotas by code."""

    def find(self, code: str) -> DefaultCacheEntryQuota | None: ...

    def save(self, item: DefaultCacheEntryQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCacheEntryQuota]: ...


@dataclass
class MemoryDefaultCacheEntryQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCacheEntryQuota]
    order: list[str]

    def find(self, code: str) -> DefaultCacheEntryQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCacheEntryQuota) -> None:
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

    def list(self) -> list[DefaultCacheEntryQuota]:
        out: list[DefaultCacheEntryQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cache_entry_quota_store() -> DefaultCacheEntryQuotaStore:
    return MemoryDefaultCacheEntryQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultCacheEntryQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCacheEntryQuotaStore
    entries: dict[str, DefaultCacheEntryQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCacheEntryQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCacheEntryQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCacheEntryQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCacheEntryQuota]:
        return self.inner.list()


def new_cached_default_cache_entry_quota_store(
    inner: MemoryDefaultCacheEntryQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultCacheEntryQuotaStore:
    return CachedDefaultCacheEntryQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCacheEntryQuotaQuery:
    """Selects default cache entry quotas. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCacheEntryQuota) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCacheEntryQuota]) -> list[DefaultCacheEntryQuota]:
        matched: list[DefaultCacheEntryQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cache_entry_quotas(
    store: DefaultCacheEntryQuotaStore,
    query: DefaultCacheEntryQuotaQuery,
) -> list[DefaultCacheEntryQuota]:
    return query.apply(store.list())


def normalize_default_cache_entry_quota_code(code: str) -> str:
    """Puts a default cache entry quota code in its canonical DCEQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCEQ-"):
        return clean
    return f"DCEQ-{clean.replace(' ', '-')}"


def default_cache_entry_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
