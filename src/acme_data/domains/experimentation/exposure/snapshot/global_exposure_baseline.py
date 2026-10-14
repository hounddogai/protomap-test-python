"""Global exposure baselines: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalExposureBaselineStatus(StrEnum):
    """Where a global exposure baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalExposureBaseline:
    """One global exposure baseline, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    approved: bool
    expires_at: int
    revision: int
    status: GlobalExposureBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExposureBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalExposureBaselineStatus) -> bool:
        match self.status:
            case GlobalExposureBaselineStatus.PLANNED:
                match next_:
                    case GlobalExposureBaselineStatus.SCHEDULED:
                        return True
                return False
            case GlobalExposureBaselineStatus.SCHEDULED:
                match next_:
                    case GlobalExposureBaselineStatus.IN_PROGRESS | GlobalExposureBaselineStatus.CANCELLED:
                        return True
                return False
            case GlobalExposureBaselineStatus.IN_PROGRESS:
                return next_ == GlobalExposureBaselineStatus.COMPLETED or next_ == GlobalExposureBaselineStatus.CANCELLED
            case GlobalExposureBaselineStatus.COMPLETED:
                match next_:
                    case GlobalExposureBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExposureBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global exposure baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.revision) + float(self.expires_at), 2)

    def copy(self) -> GlobalExposureBaseline:
        return GlobalExposureBaseline(
            code=self.code,
            label=self.label,
            active=self.active,
            approved=self.approved,
            expires_at=self.expires_at,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_exposure_baseline(code: str, label: str) -> GlobalExposureBaseline:
    """Starts a global exposure baseline in status planned."""
    return GlobalExposureBaseline(
        code=code,
        label=label,
        active=False,
        approved=False,
        expires_at=0,
        revision=0,
        status=GlobalExposureBaselineStatus.PLANNED,
    )


class GlobalExposureBaselineStore(Protocol):
    """Keeps global exposure baselines by code."""

    def find(self, code: str) -> GlobalExposureBaseline | None: ...

    def save(self, item: GlobalExposureBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExposureBaseline]: ...


@dataclass
class MemoryGlobalExposureBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExposureBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalExposureBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExposureBaseline) -> None:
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

    def list(self) -> list[GlobalExposureBaseline]:
        out: list[GlobalExposureBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_exposure_baseline_store() -> GlobalExposureBaselineStore:
    return MemoryGlobalExposureBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalExposureBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExposureBaselineStore
    entries: dict[str, GlobalExposureBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExposureBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExposureBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExposureBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExposureBaseline]:
        return self.inner.list()


def new_cached_global_exposure_baseline_store(
    inner: MemoryGlobalExposureBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalExposureBaselineStore:
    return CachedGlobalExposureBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExposureBaselineQuery:
    """Selects global exposure baselines. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExposureBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExposureBaseline]) -> list[GlobalExposureBaseline]:
        matched: list[GlobalExposureBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_exposure_baselines(
    store: GlobalExposureBaselineStore,
    query: GlobalExposureBaselineQuery,
) -> list[GlobalExposureBaseline]:
    return query.apply(store.list())


@dataclass
class GlobalExposureBaselineView:
    """How screens and exports show a global exposure baseline."""

    code_text: str
    label: str
    active: str
    approved: str
    expires_at_text: str
    revision_text: str
    status_label: str


def to_global_exposure_baseline_view(item: GlobalExposureBaseline) -> GlobalExposureBaselineView:
    return GlobalExposureBaselineView(
        code_text=item.code,
        label=item.label,
        active=f"{item.active}",
        approved=f"{item.approved}",
        expires_at_text=str(item.expires_at),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_global_exposure_baseline_views(items: list[GlobalExposureBaseline]) -> list[GlobalExposureBaselineView]:
    views: list[GlobalExposureBaselineView] = []
    for item in items:
        views.append(to_global_exposure_baseline_view(item))
    return views


def sum_global_exposure_baseline_view(view: GlobalExposureBaselineView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_expires_at) + float(parsed_revision)


def normalize_global_exposure_baseline_code(code: str) -> str:
    """Puts a global exposure baseline code in its canonical GEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEB-"):
        return clean
    return f"GEB-{clean.replace(' ', '-')}"


def global_exposure_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
