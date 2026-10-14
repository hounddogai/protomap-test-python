"""Lenient snapshot notices: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LenientSnapshotNoticeStatus(StrEnum):
    """Where a lenient snapshot notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientSnapshotNotice:
    """A lenient snapshot notice. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    margin: float
    null_ratio: float
    active: bool
    checksum: str
    amount: float
    name: str
    label: str
    approved: bool
    status: LenientSnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSnapshotNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientSnapshotNoticeStatus) -> bool:
        match self.status:
            case LenientSnapshotNoticeStatus.PLANNED:
                match next_:
                    case LenientSnapshotNoticeStatus.CANCELLED:
                        return True
                return False
            case LenientSnapshotNoticeStatus.SCHEDULED:
                return next_ == LenientSnapshotNoticeStatus.COMPLETED
            case LenientSnapshotNoticeStatus.IN_PROGRESS:
                match next_:
                    case LenientSnapshotNoticeStatus.COMPLETED:
                        return True
                return False
            case LenientSnapshotNoticeStatus.COMPLETED:
                match next_:
                    case LenientSnapshotNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient snapshot notice'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.amount * self.margin, 2)

    def copy(self) -> LenientSnapshotNotice:
        return LenientSnapshotNotice(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            margin=self.margin,
            null_ratio=self.null_ratio,
            active=self.active,
            checksum=self.checksum,
            amount=self.amount,
            name=self.name,
            label=self.label,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_snapshot_notice(code: str, title: str) -> LenientSnapshotNotice:
    """Starts a lenient snapshot notice in status planned."""
    return LenientSnapshotNotice(
        code=code,
        title=title,
        maximum=0.0,
        margin=0.0,
        null_ratio=0.0,
        active=False,
        checksum="",
        amount=0.0,
        name="",
        label="",
        approved=False,
        status=LenientSnapshotNoticeStatus.PLANNED,
    )


class LenientSnapshotNoticeStore(Protocol):
    """Keeps lenient snapshot notices by code."""

    def find(self, code: str) -> LenientSnapshotNotice | None: ...

    def save(self, item: LenientSnapshotNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSnapshotNotice]: ...


@dataclass
class MemoryLenientSnapshotNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSnapshotNotice]
    order: list[str]

    def find(self, code: str) -> LenientSnapshotNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSnapshotNotice) -> None:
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

    def list(self) -> list[LenientSnapshotNotice]:
        out: list[LenientSnapshotNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_snapshot_notice_store() -> LenientSnapshotNoticeStore:
    return MemoryLenientSnapshotNoticeStore(items={}, order=[])


@dataclass
class CachedLenientSnapshotNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSnapshotNoticeStore
    entries: dict[str, LenientSnapshotNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSnapshotNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSnapshotNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSnapshotNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSnapshotNotice]:
        return self.inner.list()


def new_cached_lenient_snapshot_notice_store(
    inner: MemoryLenientSnapshotNoticeStore,
    ttl: int,
    clock: Clock,
) -> LenientSnapshotNoticeStore:
    return CachedLenientSnapshotNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSnapshotNoticeQuery:
    """Selects lenient snapshot notices. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSnapshotNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSnapshotNotice]) -> list[LenientSnapshotNotice]:
        matched: list[LenientSnapshotNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_snapshot_notices(
    store: LenientSnapshotNoticeStore,
    query: LenientSnapshotNoticeQuery,
) -> list[LenientSnapshotNotice]:
    return query.apply(store.list())


@dataclass
class LenientSnapshotNoticeView:
    """How screens and exports show a lenient snapshot notice."""

    code: str
    title_text: str
    maximum_text: str
    margin_text: str
    null_ratio: str
    active: str
    checksum: str
    amount: str
    name: str
    label_text: str
    approved: str
    status_label: str


def to_lenient_snapshot_notice_view(item: LenientSnapshotNotice) -> LenientSnapshotNoticeView:
    return LenientSnapshotNoticeView(
        code=item.code,
        title_text=truncate(item.title, 64),
        maximum_text=format(item.maximum, ".2f"),
        margin_text=format(item.margin, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        checksum=truncate(item.checksum, 64),
        amount=format(item.amount, ".2f"),
        name=truncate(item.name, 40),
        label_text=item.label,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_snapshot_notice_views(items: list[LenientSnapshotNotice]) -> list[LenientSnapshotNoticeView]:
    views: list[LenientSnapshotNoticeView] = []
    for item in items:
        views.append(to_lenient_snapshot_notice_view(item))
    return views


def sum_lenient_snapshot_notice_view(view: LenientSnapshotNoticeView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_margin = float(view.margin_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_maximum + parsed_margin + parsed_null_ratio


def lenient_snapshot_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_snapshot_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_lenient_snapshot_notice(score: float) -> str:
    """Names the band a lenient snapshot notice score falls in."""
    if score < 11.6:
        return "watch"
    if score < 66.4:
        return "elevated"
    return "high"
