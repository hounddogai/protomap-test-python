"""Tiered schema tiers: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_mapping.batched_partition_plan_mapping import (
    BatchedPartitionPlanMapping,
    batched_partition_plan_mapping_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredSchemaTierStatus(StrEnum):
    """Where a tiered schema tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredSchemaTier:
    """One tiered schema tier, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    category: str
    expires_at: int
    drift: float
    notes: str
    region: str
    segment: str
    sample_rate: float
    status: TieredSchemaTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaTierStatus) -> bool:
        match self.status:
            case TieredSchemaTierStatus.NEW:
                return next_ == TieredSchemaTierStatus.RUNNING or next_ == TieredSchemaTierStatus.DONE
            case TieredSchemaTierStatus.QUEUED:
                return next_ == TieredSchemaTierStatus.DONE
            case TieredSchemaTierStatus.RUNNING:
                return next_ == TieredSchemaTierStatus.DONE or next_ == TieredSchemaTierStatus.FAILED
            case TieredSchemaTierStatus.DONE:
                return next_ == TieredSchemaTierStatus.FAILED
        return False

    def move_to(self, next_: TieredSchemaTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered schema tier'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.expires_at) * self.drift, 2)

    def copy(self) -> TieredSchemaTier:
        return TieredSchemaTier(
            code=self.code,
            name=self.name,
            unit=self.unit,
            category=self.category,
            expires_at=self.expires_at,
            drift=self.drift,
            notes=self.notes,
            region=self.region,
            segment=self.segment,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_schema_tier(code: str, name: str) -> TieredSchemaTier:
    """Starts a tiered schema tier in status new."""
    return TieredSchemaTier(
        code=code,
        name=name,
        unit="",
        category="",
        expires_at=0,
        drift=0.0,
        notes="",
        region="",
        segment="",
        sample_rate=0.0,
        status=TieredSchemaTierStatus.NEW,
    )


class TieredSchemaTierStore(Protocol):
    """Keeps tiered schema tiers by code."""

    def find(self, code: str) -> TieredSchemaTier | None: ...

    def save(self, item: TieredSchemaTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaTier]: ...


@dataclass
class MemoryTieredSchemaTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaTier]
    order: list[str]

    def find(self, code: str) -> TieredSchemaTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaTier) -> None:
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

    def list(self) -> list[TieredSchemaTier]:
        out: list[TieredSchemaTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_tier_store() -> TieredSchemaTierStore:
    return MemoryTieredSchemaTierStore(items={}, order=[])


@dataclass
class CachedTieredSchemaTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaTierStore
    entries: dict[str, TieredSchemaTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaTier]:
        return self.inner.list()


def new_cached_tiered_schema_tier_store(
    inner: MemoryTieredSchemaTierStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaTierStore:
    return CachedTieredSchemaTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredSchemaTierQuery:
    """Selects tiered schema tiers. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaTier) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaTier]) -> list[TieredSchemaTier]:
        matched: list[TieredSchemaTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_tiers(store: TieredSchemaTierStore, query: TieredSchemaTierQuery) -> list[TieredSchemaTier]:
    return query.apply(store.list())


@dataclass
class TieredSchemaTierView:
    """How screens and exports show a tiered schema tier."""

    code_text: str
    name: str
    unit_text: str
    category: str
    expires_at: str
    drift_text: str
    notes: str
    region: str
    segment_text: str
    sample_rate_text: str
    status_label: str


def to_tiered_schema_tier_view(item: TieredSchemaTier) -> TieredSchemaTierView:
    return TieredSchemaTierView(
        code_text=truncate(item.code, 64),
        name=item.name,
        unit_text=truncate(item.unit, 40),
        category=truncate(item.category, 80),
        expires_at=str(item.expires_at),
        drift_text=format(item.drift, ".2f"),
        notes=item.notes,
        region=truncate(item.region, 64),
        segment_text=truncate(item.segment, 80),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schema_tier_views(items: list[TieredSchemaTier]) -> list[TieredSchemaTierView]:
    views: list[TieredSchemaTierView] = []
    for item in items:
        views.append(to_tiered_schema_tier_view(item))
    return views


def sum_tiered_schema_tier_view(view: TieredSchemaTierView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_drift = float(view.drift_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_expires_at) + parsed_drift + parsed_sample_rate


def classify_tiered_schema_tier(score: float) -> str:
    """Names the band a tiered schema tier score falls in."""
    if score < 23.8:
        return "ok"
    if score < 39.8:
        return "elevated"
    if score < 53.0:
        return "low"
    return "minimal"


def tiered_schema_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def tiered_schema_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_batched_partition_plan_mappings_for_tier(
    items: list[BatchedPartitionPlanMapping],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_tiered_schema_tiers_from_mapping(items: list[BatchedPartitionPlanMapping]) -> list[TieredSchemaTier]:
    out: list[TieredSchemaTier] = []
    for item in items:
        derived = new_tiered_schema_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_tiered_schema_tier(item: TieredSchemaTier) -> str:
    return batched_partition_plan_mapping_bucket(item.adjusted_load())
