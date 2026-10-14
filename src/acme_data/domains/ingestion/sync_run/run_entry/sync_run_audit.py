"""Sync run audits: the record, its stores, calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.snapshot.cursor_snapshot import (
    CursorSnapshot,
    normalize_cursor_snapshot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class SyncRunAuditStatus(StrEnum):
    """Where a sync run audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunAudit:
    """A sync run audit as the sync run team keeps it."""

    code: str
    label: str
    accuracy: float
    channel: str
    created_at: int
    minimum: float
    rate: float
    retries: int
    status: SyncRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunAuditStatus) -> bool:
        match self.status:
            case SyncRunAuditStatus.CREATED:
                return next_ == SyncRunAuditStatus.VALIDATED or next_ == SyncRunAuditStatus.RETIRED
            case SyncRunAuditStatus.VALIDATED:
                match next_:
                    case SyncRunAuditStatus.RETIRED:
                        return True
                return False
            case SyncRunAuditStatus.PUBLISHED:
                match next_:
                    case SyncRunAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) * float(self.created_at), 2)

    def copy(self) -> SyncRunAudit:
        return SyncRunAudit(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            channel=self.channel,
            created_at=self.created_at,
            minimum=self.minimum,
            rate=self.rate,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_sync_run_audit(code: str, label: str) -> SyncRunAudit:
    """Starts a sync run audit in status created."""
    return SyncRunAudit(
        code=code,
        label=label,
        accuracy=0.0,
        channel="",
        created_at=0,
        minimum=0.0,
        rate=0.0,
        retries=0,
        status=SyncRunAuditStatus.CREATED,
    )


class SyncRunAuditStore(Protocol):
    """Keeps sync run audits by code."""

    def find(self, code: str) -> SyncRunAudit | None: ...

    def save(self, item: SyncRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunAudit]: ...


@dataclass
class MemorySyncRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunAudit]
    order: list[str]

    def find(self, code: str) -> SyncRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunAudit) -> None:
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

    def list(self) -> list[SyncRunAudit]:
        out: list[SyncRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_audit_store() -> SyncRunAuditStore:
    return MemorySyncRunAuditStore(items={}, order=[])


@dataclass
class CachedSyncRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunAuditStore
    entries: dict[str, SyncRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunAudit]:
        return self.inner.list()


def new_cached_sync_run_audit_store(inner: MemorySyncRunAuditStore, ttl: int, clock: Clock) -> SyncRunAuditStore:
    return CachedSyncRunAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunAuditQuery:
    """Selects sync run audits. Empty fields match all."""

    channel: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunAudit) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunAudit]) -> list[SyncRunAudit]:
        matched: list[SyncRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_audits(store: SyncRunAuditStore, query: SyncRunAuditQuery) -> list[SyncRunAudit]:
    return query.apply(store.list())


class SyncRunAuditAdjuster(Protocol):
    """One step of the sync run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunAudit, value: float) -> float: ...


@dataclass
class MinimumSyncRunAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSyncRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelSyncRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SyncRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunAuditEngine:
    """Runs the sync run audit steps in order and keeps a trace of each."""

    steps: list[SyncRunAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_audit_engine() -> SyncRunAuditEngine:
    return SyncRunAuditEngine(
        steps=[MinimumSyncRunAuditAdjuster(minimum=17.1), RoundingSyncRunAuditAdjuster(step=1.0), ChannelSyncRunAuditAdjuster(factors={"south": 1.13})],
        trace=[],
        floor=0.8,
        ceiling=1490.9,
    )


@dataclass
class SyncRunAuditView:
    """How screens and exports show a sync run audit."""

    code_text: str
    label: str
    accuracy_text: str
    channel_text: str
    created_at: str
    minimum: str
    rate: str
    retries_text: str
    status_label: str


def to_sync_run_audit_view(item: SyncRunAudit) -> SyncRunAuditView:
    return SyncRunAuditView(
        code_text=item.code,
        label=item.label,
        accuracy_text=format(item.accuracy, ".2f"),
        channel_text=item.channel,
        created_at=str(item.created_at),
        minimum=format(item.minimum, ".2f"),
        rate=format(item.rate, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_audit_views(items: list[SyncRunAudit]) -> list[SyncRunAuditView]:
    views: list[SyncRunAuditView] = []
    for item in items:
        views.append(to_sync_run_audit_view(item))
    return views


def sum_sync_run_audit_view(view: SyncRunAuditView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_created_at = int(view.created_at)
    parsed_minimum = float(view.minimum)
    return parsed_accuracy + float(parsed_created_at) + parsed_minimum


def sync_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def sync_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_sync_run_audit_code(code: str) -> str:
    """Puts a sync run audit code in its canonical SRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRA-"):
        return clean
    return f"SRA-{clean.replace(' ', '-')}"


def summarize_cursor_snapshots_for_audit(items: list[CursorSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_sync_run_audits_from_snapshot(items: list[CursorSnapshot]) -> list[SyncRunAudit]:
    out: list[SyncRunAudit] = []
    for item in items:
        derived = new_sync_run_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_sync_run_audit(item: SyncRunAudit) -> str:
    return normalize_cursor_snapshot_code(item.code)
