"""Warehouse credit windows: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.allocation.storage_tier_allocation import (
    normalize_storage_tier_allocation_code,
)
from acme_data.domains.costops.storage_tier.allocation.storage_tier_profile import StorageTierProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WarehouseCreditWindowStatus(StrEnum):
    """Where a warehouse credit window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditWindow:
    """The record of a warehouse credit window and its current status."""

    code: str
    label: str
    notes: str
    summary: str
    sample_rate: float
    row_count: int
    created_at: int
    revision: int
    locale: str
    checksum: str
    region: str
    status: WarehouseCreditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditWindowStatus) -> bool:
        match self.status:
            case WarehouseCreditWindowStatus.PROPOSED:
                match next_:
                    case WarehouseCreditWindowStatus.REJECTED | WarehouseCreditWindowStatus.WITHDRAWN:
                        return True
                return False
            case WarehouseCreditWindowStatus.APPROVED:
                return next_ == WarehouseCreditWindowStatus.REJECTED
            case WarehouseCreditWindowStatus.REJECTED:
                return next_ == WarehouseCreditWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: WarehouseCreditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(self.sample_rate * float(self.created_at), 2)

    def copy(self) -> WarehouseCreditWindow:
        return WarehouseCreditWindow(
            code=self.code,
            label=self.label,
            notes=self.notes,
            summary=self.summary,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            created_at=self.created_at,
            revision=self.revision,
            locale=self.locale,
            checksum=self.checksum,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_warehouse_credit_window(code: str, label: str) -> WarehouseCreditWindow:
    """Starts a warehouse credit window in status proposed."""
    return WarehouseCreditWindow(
        code=code,
        label=label,
        notes="",
        summary="",
        sample_rate=0.0,
        row_count=0,
        created_at=0,
        revision=0,
        locale="",
        checksum="",
        region="",
        status=WarehouseCreditWindowStatus.PROPOSED,
    )


class WarehouseCreditWindowStore(Protocol):
    """Keeps warehouse credit windows by code."""

    def find(self, code: str) -> WarehouseCreditWindow | None: ...

    def save(self, item: WarehouseCreditWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditWindow]: ...


@dataclass
class MemoryWarehouseCreditWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditWindow]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditWindow) -> None:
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

    def list(self) -> list[WarehouseCreditWindow]:
        out: list[WarehouseCreditWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_window_store() -> WarehouseCreditWindowStore:
    return MemoryWarehouseCreditWindowStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditWindowStore
    entries: dict[str, WarehouseCreditWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditWindow]:
        return self.inner.list()


def new_cached_warehouse_credit_window_store(
    inner: MemoryWarehouseCreditWindowStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditWindowStore:
    return CachedWarehouseCreditWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditWindowQuery:
    """Selects warehouse credit windows. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditWindow]) -> list[WarehouseCreditWindow]:
        matched: list[WarehouseCreditWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_windows(
    store: WarehouseCreditWindowStore,
    query: WarehouseCreditWindowQuery,
) -> list[WarehouseCreditWindow]:
    return query.apply(store.list())


def normalize_warehouse_credit_window_code(code: str) -> str:
    """Puts a warehouse credit window code in its canonical WCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCW-"):
        return clean
    return f"WCW-{clean.replace(' ', '-')}"


def probe_warehouse_credit_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def warehouse_credit_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_storage_tier_profiles_for_window(items: list[StorageTierProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_warehouse_credit_windows_from_profile(items: list[StorageTierProfile]) -> list[WarehouseCreditWindow]:
    out: list[WarehouseCreditWindow] = []
    for item in items:
        derived = new_warehouse_credit_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_warehouse_credit_window(item: WarehouseCreditWindow) -> str:
    return normalize_storage_tier_allocation_code(item.code)
