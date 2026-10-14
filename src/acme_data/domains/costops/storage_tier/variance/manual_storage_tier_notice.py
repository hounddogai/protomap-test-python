"""Manual storage tier notices: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.quota.legacy_storage_tier_cycle import LegacyStorageTierCycle
from acme_data.domains.costops.storage_tier.quota.storage_tier_milestone import (
    normalize_storage_tier_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualStorageTierNoticeStatus(StrEnum):
    """Where a manual storage tier notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualStorageTierNotice:
    """A manual storage tier notice. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    freshness_hours: int
    maximum: float
    country: str
    status: ManualStorageTierNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStorageTierNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualStorageTierNoticeStatus) -> bool:
        match self.status:
            case ManualStorageTierNoticeStatus.NEW:
                return next_ == ManualStorageTierNoticeStatus.DONE or next_ == ManualStorageTierNoticeStatus.FAILED
            case ManualStorageTierNoticeStatus.QUEUED:
                match next_:
                    case ManualStorageTierNoticeStatus.DONE:
                        return True
                return False
            case ManualStorageTierNoticeStatus.RUNNING:
                match next_:
                    case ManualStorageTierNoticeStatus.FAILED:
                        return True
                return False
            case ManualStorageTierNoticeStatus.DONE:
                match next_:
                    case ManualStorageTierNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualStorageTierNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual storage tier notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.quantity), 2)

    def copy(self) -> ManualStorageTierNotice:
        return ManualStorageTierNotice(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_storage_tier_notice(code: str, title: str) -> ManualStorageTierNotice:
    """Starts a manual storage tier notice in status new."""
    return ManualStorageTierNotice(
        code=code,
        title=title,
        quantity=0,
        freshness_hours=0,
        maximum=0.0,
        country="",
        status=ManualStorageTierNoticeStatus.NEW,
    )


class ManualStorageTierNoticeStore(Protocol):
    """Keeps manual storage tier notices by code."""

    def find(self, code: str) -> ManualStorageTierNotice | None: ...

    def save(self, item: ManualStorageTierNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStorageTierNotice]: ...


@dataclass
class MemoryManualStorageTierNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStorageTierNotice]
    order: list[str]

    def find(self, code: str) -> ManualStorageTierNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStorageTierNotice) -> None:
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

    def list(self) -> list[ManualStorageTierNotice]:
        out: list[ManualStorageTierNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_storage_tier_notice_store() -> ManualStorageTierNoticeStore:
    return MemoryManualStorageTierNoticeStore(items={}, order=[])


@dataclass
class CachedManualStorageTierNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStorageTierNoticeStore
    entries: dict[str, ManualStorageTierNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStorageTierNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStorageTierNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStorageTierNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStorageTierNotice]:
        return self.inner.list()


def new_cached_manual_storage_tier_notice_store(
    inner: MemoryManualStorageTierNoticeStore,
    ttl: int,
    clock: Clock,
) -> ManualStorageTierNoticeStore:
    return CachedManualStorageTierNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStorageTierNoticeQuery:
    """Selects manual storage tier notices. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStorageTierNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStorageTierNotice]) -> list[ManualStorageTierNotice]:
        matched: list[ManualStorageTierNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_storage_tier_notices(
    store: ManualStorageTierNoticeStore,
    query: ManualStorageTierNoticeQuery,
) -> list[ManualStorageTierNotice]:
    return query.apply(store.list())


def probe_manual_storage_tier_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-storage-tier-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_storage_tier_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_storage_tier_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71595.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71595.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_storage_tier_notice_code(code: str) -> str:
    """Puts a manual storage tier notice code in its canonical MSTN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSTN-"):
        return clean
    return f"MSTN-{clean.replace(' ', '-')}"


def summarize_legacy_storage_tier_cycles_for_notice(items: list[LegacyStorageTierCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_manual_storage_tier_notices_from_cycle(
    items: list[LegacyStorageTierCycle],
) -> list[ManualStorageTierNotice]:
    out: list[ManualStorageTierNotice] = []
    for item in items:
        derived = new_manual_storage_tier_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_manual_storage_tier_notice(item: ManualStorageTierNotice) -> str:
    return normalize_storage_tier_milestone_code(item.code)
