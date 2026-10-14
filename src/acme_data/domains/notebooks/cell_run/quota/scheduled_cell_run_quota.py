"""Scheduled cell run quotas: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.override_item.cell_run_policy import (
    CellRunPolicy,
    normalize_cell_run_policy_code,
)
from acme_data.domains.notebooks.notebook.entry.notebook_cycle import notebook_cycle_weight
from acme_data.domains.notebooks.notebook.entry.primary_notebook_entry import PrimaryNotebookEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCellRunQuotaStatus(StrEnum):
    """Where a scheduled cell run quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledCellRunQuota:
    """A scheduled cell run quota as the cell run team keeps it."""

    code: str
    label: str
    created_at: int
    maximum: float
    attributes: dict[str, str]
    threshold: float
    row_count: int
    source: str
    sample_rate: float
    feature_name: str
    summary: str
    status: ScheduledCellRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCellRunQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCellRunQuotaStatus) -> bool:
        match self.status:
            case ScheduledCellRunQuotaStatus.NEW:
                match next_:
                    case ScheduledCellRunQuotaStatus.RUNNING:
                        return True
                return False
            case ScheduledCellRunQuotaStatus.QUEUED:
                return next_ == ScheduledCellRunQuotaStatus.DONE
            case ScheduledCellRunQuotaStatus.RUNNING:
                match next_:
                    case ScheduledCellRunQuotaStatus.DONE | ScheduledCellRunQuotaStatus.FAILED:
                        return True
                return False
            case ScheduledCellRunQuotaStatus.DONE:
                match next_:
                    case ScheduledCellRunQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCellRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cell run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(self.maximum * float(self.created_at), 2)

    def copy(self) -> ScheduledCellRunQuota:
        return ScheduledCellRunQuota(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            maximum=self.maximum,
            attributes=self.attributes,
            threshold=self.threshold,
            row_count=self.row_count,
            source=self.source,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_cell_run_quota(code: str, label: str) -> ScheduledCellRunQuota:
    """Starts a scheduled cell run quota in status new."""
    return ScheduledCellRunQuota(
        code=code,
        label=label,
        created_at=0,
        maximum=0.0,
        attributes={},
        threshold=0.0,
        row_count=0,
        source="",
        sample_rate=0.0,
        feature_name="",
        summary="",
        status=ScheduledCellRunQuotaStatus.NEW,
    )


class ScheduledCellRunQuotaStore(Protocol):
    """Keeps scheduled cell run quotas by code."""

    def find(self, code: str) -> ScheduledCellRunQuota | None: ...

    def save(self, item: ScheduledCellRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCellRunQuota]: ...


@dataclass
class MemoryScheduledCellRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCellRunQuota]
    order: list[str]

    def find(self, code: str) -> ScheduledCellRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCellRunQuota) -> None:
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

    def list(self) -> list[ScheduledCellRunQuota]:
        out: list[ScheduledCellRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cell_run_quota_store() -> ScheduledCellRunQuotaStore:
    return MemoryScheduledCellRunQuotaStore(items={}, order=[])


@dataclass
class CachedScheduledCellRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCellRunQuotaStore
    entries: dict[str, ScheduledCellRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCellRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCellRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCellRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCellRunQuota]:
        return self.inner.list()


def new_cached_scheduled_cell_run_quota_store(
    inner: MemoryScheduledCellRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCellRunQuotaStore:
    return CachedScheduledCellRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCellRunQuotaQuery:
    """Selects scheduled cell run quotas. Empty fields match all."""

    source: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCellRunQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCellRunQuota]) -> list[ScheduledCellRunQuota]:
        matched: list[ScheduledCellRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cell_run_quotas(
    store: ScheduledCellRunQuotaStore,
    query: ScheduledCellRunQuotaQuery,
) -> list[ScheduledCellRunQuota]:
    return query.apply(store.list())


def probe_scheduled_cell_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cell-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_cell_run_quota_code(code: str) -> str:
    """Puts a scheduled cell run quota code in its canonical SCRQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRQ-"):
        return clean
    return f"SCRQ-{clean.replace(' ', '-')}"


def merge_scheduled_cell_run_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_cell_run_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_cell_run_policies_for_quota(items: list[CellRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_cell_run_quotas_from_policy(items: list[CellRunPolicy]) -> list[ScheduledCellRunQuota]:
    out: list[ScheduledCellRunQuota] = []
    for item in items:
        derived = new_scheduled_cell_run_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_scheduled_cell_run_quota(item: ScheduledCellRunQuota) -> str:
    return normalize_cell_run_policy_code(item.code)


def summarize_primary_notebook_entries_for_quota(items: list[PrimaryNotebookEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_scheduled_cell_run_quotas_from_entry(items: list[PrimaryNotebookEntry]) -> list[ScheduledCellRunQuota]:
    out: list[ScheduledCellRunQuota] = []
    for item in items:
        derived = new_scheduled_cell_run_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_scheduled_cell_run_quota(item: ScheduledCellRunQuota) -> float:
    return notebook_cycle_weight(3, True)
