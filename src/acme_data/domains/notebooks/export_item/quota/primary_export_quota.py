"""Primary export quotas: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryExportQuotaStatus(StrEnum):
    """Where a primary export quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryExportQuota:
    """The record of a primary export quota and its current status."""

    code: str
    name: str
    title: str
    expires_at: int
    label: str
    priority: int
    attributes: dict[str, str]
    retries: int
    status: PrimaryExportQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportQuotaStatus) -> bool:
        match self.status:
            case PrimaryExportQuotaStatus.DRAFT:
                return next_ == PrimaryExportQuotaStatus.CLOSED
            case PrimaryExportQuotaStatus.PENDING:
                return next_ == PrimaryExportQuotaStatus.CLOSED
            case PrimaryExportQuotaStatus.ACTIVE:
                return next_ == PrimaryExportQuotaStatus.SUSPENDED or next_ == PrimaryExportQuotaStatus.CLOSED
            case PrimaryExportQuotaStatus.SUSPENDED:
                match next_:
                    case PrimaryExportQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExportQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.priority) + float(self.expires_at), 2)

    def copy(self) -> PrimaryExportQuota:
        return PrimaryExportQuota(
            code=self.code,
            name=self.name,
            title=self.title,
            expires_at=self.expires_at,
            label=self.label,
            priority=self.priority,
            attributes=self.attributes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_export_quota(code: str, name: str) -> PrimaryExportQuota:
    """Starts a primary export quota in status draft."""
    return PrimaryExportQuota(
        code=code,
        name=name,
        title="",
        expires_at=0,
        label="",
        priority=0,
        attributes={},
        retries=0,
        status=PrimaryExportQuotaStatus.DRAFT,
    )


class PrimaryExportQuotaStore(Protocol):
    """Keeps primary export quotas by code."""

    def find(self, code: str) -> PrimaryExportQuota | None: ...

    def save(self, item: PrimaryExportQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExportQuota]: ...


@dataclass
class MemoryPrimaryExportQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExportQuota]
    order: list[str]

    def find(self, code: str) -> PrimaryExportQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExportQuota) -> None:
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

    def list(self) -> list[PrimaryExportQuota]:
        out: list[PrimaryExportQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_export_quota_store() -> PrimaryExportQuotaStore:
    return MemoryPrimaryExportQuotaStore(items={}, order=[])


@dataclass
class CachedPrimaryExportQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExportQuotaStore
    entries: dict[str, PrimaryExportQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExportQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExportQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExportQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExportQuota]:
        return self.inner.list()


def new_cached_primary_export_quota_store(
    inner: MemoryPrimaryExportQuotaStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExportQuotaStore:
    return CachedPrimaryExportQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExportQuotaQuery:
    """Selects primary export quotas. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExportQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExportQuota]) -> list[PrimaryExportQuota]:
        matched: list[PrimaryExportQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_export_quotas(
    store: PrimaryExportQuotaStore,
    query: PrimaryExportQuotaQuery,
) -> list[PrimaryExportQuota]:
    return query.apply(store.list())


@dataclass
class PrimaryExportQuotaView:
    """How screens and exports show a primary export quota."""

    code: str
    name: str
    title_text: str
    expires_at: str
    label: str
    priority: str
    retries: str
    status_label: str


def to_primary_export_quota_view(item: PrimaryExportQuota) -> PrimaryExportQuotaView:
    return PrimaryExportQuotaView(
        code=item.code,
        name=item.name,
        title_text=truncate(item.title, 64),
        expires_at=str(item.expires_at),
        label=item.label,
        priority=str(item.priority),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_quota_views(items: list[PrimaryExportQuota]) -> list[PrimaryExportQuotaView]:
    views: list[PrimaryExportQuotaView] = []
    for item in items:
        views.append(to_primary_export_quota_view(item))
    return views


def sum_primary_export_quota_view(view: PrimaryExportQuotaView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    return float(parsed_expires_at) + float(parsed_priority) + float(parsed_retries)


def primary_export_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55739.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55739.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_export_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
