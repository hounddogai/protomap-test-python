"""Manual replay estimates: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ManualReplayEstimateStatus(StrEnum):
    """Where a manual replay estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualReplayEstimate:
    """A manual replay estimate as the replay team keeps it."""

    code: str
    label: str
    expires_at: int
    archived: bool
    approved: bool
    accuracy: float
    reviewer: str
    version: int
    model_id: str
    owner_id: str
    category: str
    status: ManualReplayEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualReplayEstimateStatus) -> bool:
        match self.status:
            case ManualReplayEstimateStatus.NEW:
                match next_:
                    case ManualReplayEstimateStatus.QUEUED | ManualReplayEstimateStatus.DONE:
                        return True
                return False
            case ManualReplayEstimateStatus.QUEUED:
                return next_ == ManualReplayEstimateStatus.DONE or next_ == ManualReplayEstimateStatus.FAILED
            case ManualReplayEstimateStatus.RUNNING:
                return next_ == ManualReplayEstimateStatus.FAILED
            case ManualReplayEstimateStatus.DONE:
                match next_:
                    case ManualReplayEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualReplayEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.accuracy * float(self.expires_at), 2)

    def copy(self) -> ManualReplayEstimate:
        return ManualReplayEstimate(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            archived=self.archived,
            approved=self.approved,
            accuracy=self.accuracy,
            reviewer=self.reviewer,
            version=self.version,
            model_id=self.model_id,
            owner_id=self.owner_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_replay_estimate(code: str, label: str) -> ManualReplayEstimate:
    """Starts a manual replay estimate in status new."""
    return ManualReplayEstimate(
        code=code,
        label=label,
        expires_at=0,
        archived=False,
        approved=False,
        accuracy=0.0,
        reviewer="",
        version=0,
        model_id="",
        owner_id="",
        category="",
        status=ManualReplayEstimateStatus.NEW,
    )


class ManualReplayEstimateStore(Protocol):
    """Keeps manual replay estimates by code."""

    def find(self, code: str) -> ManualReplayEstimate | None: ...

    def save(self, item: ManualReplayEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayEstimate]: ...


@dataclass
class MemoryManualReplayEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayEstimate]
    order: list[str]

    def find(self, code: str) -> ManualReplayEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayEstimate) -> None:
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

    def list(self) -> list[ManualReplayEstimate]:
        out: list[ManualReplayEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_estimate_store() -> ManualReplayEstimateStore:
    return MemoryManualReplayEstimateStore(items={}, order=[])


@dataclass
class CachedManualReplayEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayEstimateStore
    entries: dict[str, ManualReplayEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayEstimate]:
        return self.inner.list()


def new_cached_manual_replay_estimate_store(
    inner: MemoryManualReplayEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayEstimateStore:
    return CachedManualReplayEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualReplayEstimateQuery:
    """Selects manual replay estimates. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayEstimate]) -> list[ManualReplayEstimate]:
        matched: list[ManualReplayEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_estimates(
    store: ManualReplayEstimateStore,
    query: ManualReplayEstimateQuery,
) -> list[ManualReplayEstimate]:
    return query.apply(store.list())


@dataclass
class ManualReplayEstimateView:
    """How screens and exports show a manual replay estimate."""

    code: str
    label_text: str
    expires_at: str
    archived: str
    approved: str
    accuracy_text: str
    reviewer: str
    version_text: str
    model_id: str
    owner_id_text: str
    category: str
    status_label: str


def to_manual_replay_estimate_view(item: ManualReplayEstimate) -> ManualReplayEstimateView:
    return ManualReplayEstimateView(
        code=item.code,
        label_text=item.label,
        expires_at=str(item.expires_at),
        archived=f"{item.archived}",
        approved=f"{item.approved}",
        accuracy_text=format(item.accuracy, ".2f"),
        reviewer=item.reviewer,
        version_text=str(item.version),
        model_id=item.model_id,
        owner_id_text=truncate(item.owner_id, 80),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_manual_replay_estimate_views(items: list[ManualReplayEstimate]) -> list[ManualReplayEstimateView]:
    views: list[ManualReplayEstimateView] = []
    for item in items:
        views.append(to_manual_replay_estimate_view(item))
    return views


def sum_manual_replay_estimate_view(view: ManualReplayEstimateView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_accuracy = float(view.accuracy_text)
    parsed_version = int(view.version_text)
    return float(parsed_expires_at) + parsed_accuracy + float(parsed_version)


def manual_replay_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96301.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_replay_estimate_code(code: str) -> str:
    """Puts a manual replay estimate code in its canonical MRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRE-"):
        return clean
    return f"MRE-{clean.replace(' ', '-')}"


def merge_manual_replay_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
