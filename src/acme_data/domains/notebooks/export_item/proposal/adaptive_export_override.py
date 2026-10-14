"""Adaptive export overrides: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveExportOverrideStatus(StrEnum):
    """Where a adaptive export override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveExportOverride:
    """The record of a adaptive export override and its current status."""

    code: str
    label: str
    region: str
    source: str
    created_at: int
    budget: float
    country: str
    external_ref: str
    status: AdaptiveExportOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExportOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExportOverrideStatus) -> bool:
        match self.status:
            case AdaptiveExportOverrideStatus.PROPOSED:
                match next_:
                    case AdaptiveExportOverrideStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveExportOverrideStatus.APPROVED:
                return next_ == AdaptiveExportOverrideStatus.WITHDRAWN
            case AdaptiveExportOverrideStatus.REJECTED:
                return next_ == AdaptiveExportOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: AdaptiveExportOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive export override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(float(self.created_at) - self.budget, 2)

    def copy(self) -> AdaptiveExportOverride:
        return AdaptiveExportOverride(
            code=self.code,
            label=self.label,
            region=self.region,
            source=self.source,
            created_at=self.created_at,
            budget=self.budget,
            country=self.country,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_export_override(code: str, label: str) -> AdaptiveExportOverride:
    """Starts a adaptive export override in status proposed."""
    return AdaptiveExportOverride(
        code=code,
        label=label,
        region="",
        source="",
        created_at=0,
        budget=0.0,
        country="",
        external_ref="",
        status=AdaptiveExportOverrideStatus.PROPOSED,
    )


class AdaptiveExportOverrideStore(Protocol):
    """Keeps adaptive export overrides by code."""

    def find(self, code: str) -> AdaptiveExportOverride | None: ...

    def save(self, item: AdaptiveExportOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExportOverride]: ...


@dataclass
class MemoryAdaptiveExportOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExportOverride]
    order: list[str]

    def find(self, code: str) -> AdaptiveExportOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExportOverride) -> None:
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

    def list(self) -> list[AdaptiveExportOverride]:
        out: list[AdaptiveExportOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_export_override_store() -> AdaptiveExportOverrideStore:
    return MemoryAdaptiveExportOverrideStore(items={}, order=[])


@dataclass
class CachedAdaptiveExportOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExportOverrideStore
    entries: dict[str, AdaptiveExportOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExportOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExportOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExportOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExportOverride]:
        return self.inner.list()


def new_cached_adaptive_export_override_store(
    inner: MemoryAdaptiveExportOverrideStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExportOverrideStore:
    return CachedAdaptiveExportOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExportOverrideQuery:
    """Selects adaptive export overrides. Empty fields match all."""

    region: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExportOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExportOverride]) -> list[AdaptiveExportOverride]:
        matched: list[AdaptiveExportOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_export_overrides(
    store: AdaptiveExportOverrideStore,
    query: AdaptiveExportOverrideQuery,
) -> list[AdaptiveExportOverride]:
    return query.apply(store.list())


def adaptive_export_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_export_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_adaptive_export_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
