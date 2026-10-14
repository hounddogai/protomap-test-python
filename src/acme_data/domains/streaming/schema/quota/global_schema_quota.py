"""Global schema quotas: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalSchemaQuotaStatus(StrEnum):
    """Where a global schema quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalSchemaQuota:
    """A global schema quota. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    weight: float
    priority: int
    created_at: int
    margin: float
    approved: bool
    starts_at: int
    floor_value: float
    status: GlobalSchemaQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaQuotaStatus) -> bool:
        match self.status:
            case GlobalSchemaQuotaStatus.CREATED:
                return next_ == GlobalSchemaQuotaStatus.VALIDATED or next_ == GlobalSchemaQuotaStatus.PUBLISHED
            case GlobalSchemaQuotaStatus.VALIDATED:
                return next_ == GlobalSchemaQuotaStatus.RETIRED
            case GlobalSchemaQuotaStatus.PUBLISHED:
                return next_ == GlobalSchemaQuotaStatus.RETIRED
        return False

    def move_to(self, next_: GlobalSchemaQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global schema quota'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.weight - float(self.starts_at), 2)

    def copy(self) -> GlobalSchemaQuota:
        return GlobalSchemaQuota(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            weight=self.weight,
            priority=self.priority,
            created_at=self.created_at,
            margin=self.margin,
            approved=self.approved,
            starts_at=self.starts_at,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_schema_quota(code: str, title: str) -> GlobalSchemaQuota:
    """Starts a global schema quota in status created."""
    return GlobalSchemaQuota(
        code=code,
        title=title,
        owner_id="",
        weight=0.0,
        priority=0,
        created_at=0,
        margin=0.0,
        approved=False,
        starts_at=0,
        floor_value=0.0,
        status=GlobalSchemaQuotaStatus.CREATED,
    )


class GlobalSchemaQuotaStore(Protocol):
    """Keeps global schema quotas by code."""

    def find(self, code: str) -> GlobalSchemaQuota | None: ...

    def save(self, item: GlobalSchemaQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchemaQuota]: ...


@dataclass
class MemoryGlobalSchemaQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchemaQuota]
    order: list[str]

    def find(self, code: str) -> GlobalSchemaQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchemaQuota) -> None:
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

    def list(self) -> list[GlobalSchemaQuota]:
        out: list[GlobalSchemaQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schema_quota_store() -> GlobalSchemaQuotaStore:
    return MemoryGlobalSchemaQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalSchemaQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchemaQuotaStore
    entries: dict[str, GlobalSchemaQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchemaQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchemaQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchemaQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchemaQuota]:
        return self.inner.list()


def new_cached_global_schema_quota_store(
    inner: MemoryGlobalSchemaQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchemaQuotaStore:
    return CachedGlobalSchemaQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalSchemaQuotaQuery:
    """Selects global schema quotas. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchemaQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchemaQuota]) -> list[GlobalSchemaQuota]:
        matched: list[GlobalSchemaQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schema_quotas(
    store: GlobalSchemaQuotaStore,
    query: GlobalSchemaQuotaQuery,
) -> list[GlobalSchemaQuota]:
    return query.apply(store.list())


@dataclass
class GlobalSchemaQuotaView:
    """How screens and exports show a global schema quota."""

    code: str
    title: str
    owner_id: str
    weight: str
    priority: str
    created_at: str
    margin: str
    approved: str
    starts_at: str
    floor_value: str
    status_label: str


def to_global_schema_quota_view(item: GlobalSchemaQuota) -> GlobalSchemaQuotaView:
    return GlobalSchemaQuotaView(
        code=item.code,
        title=item.title,
        owner_id=item.owner_id,
        weight=format(item.weight, ".2f"),
        priority=str(item.priority),
        created_at=str(item.created_at),
        margin=format(item.margin, ".2f"),
        approved=f"{item.approved}",
        starts_at=str(item.starts_at),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_schema_quota_views(items: list[GlobalSchemaQuota]) -> list[GlobalSchemaQuotaView]:
    views: list[GlobalSchemaQuotaView] = []
    for item in items:
        views.append(to_global_schema_quota_view(item))
    return views


def sum_global_schema_quota_view(view: GlobalSchemaQuotaView) -> float:
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority)
    parsed_created_at = int(view.created_at)
    return parsed_weight + float(parsed_priority) + float(parsed_created_at)


@dataclass
class GlobalSchemaQuotaReport:
    """Totals of global schema quotas by title."""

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


def build_global_schema_quota_report(
    title: str,
    items: list[GlobalSchemaQuota],
    clock: Clock,
) -> GlobalSchemaQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalSchemaQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_schema_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def global_schema_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69664.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69664.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_schema_quota_code(code: str) -> str:
    """Puts a global schema quota code in its canonical GSQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSQ-"):
        return clean
    return f"GSQ-{clean.replace(' ', '-')}"


def global_schema_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
