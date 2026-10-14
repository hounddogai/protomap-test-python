"""Manual cache entry segments: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualCacheEntrySegmentStatus(StrEnum):
    """Where a manual cache entry segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualCacheEntrySegment:
    """One manual cache entry segment, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    approved: bool
    maximum: float
    window_days: int
    partition: str
    ceiling: float
    contact_email: str
    sequence: int
    status: ManualCacheEntrySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntrySegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntrySegmentStatus) -> bool:
        match self.status:
            case ManualCacheEntrySegmentStatus.OPEN:
                return next_ == ManualCacheEntrySegmentStatus.RESOLVED or next_ == ManualCacheEntrySegmentStatus.REOPENED
            case ManualCacheEntrySegmentStatus.IN_REVIEW:
                match next_:
                    case ManualCacheEntrySegmentStatus.RESOLVED | ManualCacheEntrySegmentStatus.REOPENED:
                        return True
                return False
            case ManualCacheEntrySegmentStatus.RESOLVED:
                match next_:
                    case ManualCacheEntrySegmentStatus.REOPENED | ManualCacheEntrySegmentStatus.ARCHIVED:
                        return True
                return False
            case ManualCacheEntrySegmentStatus.REOPENED:
                match next_:
                    case ManualCacheEntrySegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCacheEntrySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual cache entry segment'} {self.code}"

    def net_total(self) -> float:
        return round(self.ceiling + float(self.sequence), 2)

    def copy(self) -> ManualCacheEntrySegment:
        return ManualCacheEntrySegment(
            code=self.code,
            label=self.label,
            active=self.active,
            approved=self.approved,
            maximum=self.maximum,
            window_days=self.window_days,
            partition=self.partition,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_cache_entry_segment(code: str, label: str) -> ManualCacheEntrySegment:
    """Starts a manual cache entry segment in status open."""
    return ManualCacheEntrySegment(
        code=code,
        label=label,
        active=False,
        approved=False,
        maximum=0.0,
        window_days=0,
        partition="",
        ceiling=0.0,
        contact_email="",
        sequence=0,
        status=ManualCacheEntrySegmentStatus.OPEN,
    )


class ManualCacheEntrySegmentStore(Protocol):
    """Keeps manual cache entry segments by code."""

    def find(self, code: str) -> ManualCacheEntrySegment | None: ...

    def save(self, item: ManualCacheEntrySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntrySegment]: ...


@dataclass
class MemoryManualCacheEntrySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntrySegment]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntrySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntrySegment) -> None:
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

    def list(self) -> list[ManualCacheEntrySegment]:
        out: list[ManualCacheEntrySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_segment_store() -> ManualCacheEntrySegmentStore:
    return MemoryManualCacheEntrySegmentStore(items={}, order=[])


@dataclass
class CachedManualCacheEntrySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntrySegmentStore
    entries: dict[str, ManualCacheEntrySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntrySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntrySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntrySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntrySegment]:
        return self.inner.list()


def new_cached_manual_cache_entry_segment_store(
    inner: MemoryManualCacheEntrySegmentStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntrySegmentStore:
    return CachedManualCacheEntrySegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntrySegmentQuery:
    """Selects manual cache entry segments. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntrySegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntrySegment]) -> list[ManualCacheEntrySegment]:
        matched: list[ManualCacheEntrySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_segments(
    store: ManualCacheEntrySegmentStore,
    query: ManualCacheEntrySegmentQuery,
) -> list[ManualCacheEntrySegment]:
    return query.apply(store.list())


@dataclass
class ManualCacheEntrySegmentView:
    """How screens and exports show a manual cache entry segment."""

    code: str
    label_text: str
    active: str
    approved: str
    maximum: str
    window_days: str
    partition: str
    ceiling_text: str
    contact_email: str
    sequence: str
    status_label: str


def to_manual_cache_entry_segment_view(item: ManualCacheEntrySegment) -> ManualCacheEntrySegmentView:
    return ManualCacheEntrySegmentView(
        code=item.code,
        label_text=item.label,
        active=f"{item.active}",
        approved=f"{item.approved}",
        maximum=format(item.maximum, ".2f"),
        window_days=str(item.window_days),
        partition=item.partition,
        ceiling_text=format(item.ceiling, ".2f"),
        contact_email=item.contact_email,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_manual_cache_entry_segment_views(items: list[ManualCacheEntrySegment]) -> list[ManualCacheEntrySegmentView]:
    views: list[ManualCacheEntrySegmentView] = []
    for item in items:
        views.append(to_manual_cache_entry_segment_view(item))
    return views


def sum_manual_cache_entry_segment_view(view: ManualCacheEntrySegmentView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_window_days = int(view.window_days)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_maximum + float(parsed_window_days) + parsed_ceiling


def normalize_manual_cache_entry_segment_code(code: str) -> str:
    """Puts a manual cache entry segment code in its canonical MCES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCES-"):
        return clean
    return f"MCES-{clean.replace(' ', '-')}"


def manual_cache_entry_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_manual_cache_entry_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_cache_entry_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
