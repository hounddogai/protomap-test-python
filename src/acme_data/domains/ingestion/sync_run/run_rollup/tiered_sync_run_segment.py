"""Tiered sync run segments: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredSyncRunSegmentStatus(StrEnum):
    """Where a tiered sync run segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredSyncRunSegment:
    """A tiered sync run segment. Its code is unique within a tenant."""

    code: str
    title: str
    cost: float
    channel: str
    category: str
    updated_at: int
    floor_value: float
    ceiling: float
    ends_at: int
    status: TieredSyncRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSyncRunSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSyncRunSegmentStatus) -> bool:
        match self.status:
            case TieredSyncRunSegmentStatus.REQUESTED:
                return next_ == TieredSyncRunSegmentStatus.REVOKED
            case TieredSyncRunSegmentStatus.GRANTED:
                return next_ == TieredSyncRunSegmentStatus.REVOKED
            case TieredSyncRunSegmentStatus.REVOKED:
                match next_:
                    case TieredSyncRunSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredSyncRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered sync run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered sync run segment'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.ends_at) + float(self.updated_at), 2)

    def copy(self) -> TieredSyncRunSegment:
        return TieredSyncRunSegment(
            code=self.code,
            title=self.title,
            cost=self.cost,
            channel=self.channel,
            category=self.category,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_sync_run_segment(code: str, title: str) -> TieredSyncRunSegment:
    """Starts a tiered sync run segment in status requested."""
    return TieredSyncRunSegment(
        code=code,
        title=title,
        cost=0.0,
        channel="",
        category="",
        updated_at=0,
        floor_value=0.0,
        ceiling=0.0,
        ends_at=0,
        status=TieredSyncRunSegmentStatus.REQUESTED,
    )


class TieredSyncRunSegmentRule(Protocol):
    """A rule a tiered sync run segment must pass. Check returns its problems, or none."""

    def check(self, item: TieredSyncRunSegment) -> list[str]: ...


@dataclass
class TieredSyncRunSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredSyncRunSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TieredSyncRunSegmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredSyncRunSegment) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunSegmentCategoryLengthRule:
    max_length: int

    def check(self, item: TieredSyncRunSegment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSyncRunSegmentValidator:
    """Runs every rule of a tiered sync run segment."""

    rules: list[TieredSyncRunSegmentRule]

    def validate(self, item: TieredSyncRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSyncRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSyncRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_sync_run_segment_validator() -> TieredSyncRunSegmentValidator:
    return TieredSyncRunSegmentValidator(
        rules=[TieredSyncRunSegmentAllowedCodeRule(allowed=["batched"]), TieredSyncRunSegmentUpdatedAtRangeRule(min=80, max=1000), TieredSyncRunSegmentCategoryLengthRule(max_length=86400)],
    )


class TieredSyncRunSegmentStore(Protocol):
    """Keeps tiered sync run segments by code."""

    def find(self, code: str) -> TieredSyncRunSegment | None: ...

    def save(self, item: TieredSyncRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSyncRunSegment]: ...


@dataclass
class MemoryTieredSyncRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSyncRunSegment]
    order: list[str]

    def find(self, code: str) -> TieredSyncRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSyncRunSegment) -> None:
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

    def list(self) -> list[TieredSyncRunSegment]:
        out: list[TieredSyncRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_sync_run_segment_store() -> TieredSyncRunSegmentStore:
    return MemoryTieredSyncRunSegmentStore(items={}, order=[])


@dataclass
class CachedTieredSyncRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSyncRunSegmentStore
    entries: dict[str, TieredSyncRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSyncRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSyncRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSyncRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSyncRunSegment]:
        return self.inner.list()


def new_cached_tiered_sync_run_segment_store(
    inner: MemoryTieredSyncRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> TieredSyncRunSegmentStore:
    return CachedTieredSyncRunSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSyncRunSegmentQuery:
    """Selects tiered sync run segments. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSyncRunSegment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSyncRunSegment]) -> list[TieredSyncRunSegment]:
        matched: list[TieredSyncRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_sync_run_segments(
    store: TieredSyncRunSegmentStore,
    query: TieredSyncRunSegmentQuery,
) -> list[TieredSyncRunSegment]:
    return query.apply(store.list())


@dataclass
class TieredSyncRunSegmentView:
    """How screens and exports show a tiered sync run segment."""

    code: str
    title_text: str
    cost: str
    channel_text: str
    category: str
    updated_at_text: str
    floor_value: str
    ceiling: str
    ends_at_text: str
    status_label: str


def to_tiered_sync_run_segment_view(item: TieredSyncRunSegment) -> TieredSyncRunSegmentView:
    return TieredSyncRunSegmentView(
        code=item.code,
        title_text=item.title,
        cost=format(item.cost, ".2f"),
        channel_text=truncate(item.channel, 40),
        category=truncate(item.category, 80),
        updated_at_text=str(item.updated_at),
        floor_value=format(item.floor_value, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_sync_run_segment_views(items: list[TieredSyncRunSegment]) -> list[TieredSyncRunSegmentView]:
    views: list[TieredSyncRunSegmentView] = []
    for item in items:
        views.append(to_tiered_sync_run_segment_view(item))
    return views


def sum_tiered_sync_run_segment_view(view: TieredSyncRunSegmentView) -> float:
    parsed_cost = float(view.cost)
    parsed_updated_at = int(view.updated_at_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_cost + float(parsed_updated_at) + parsed_floor_value


def tiered_sync_run_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_tiered_sync_run_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_sync_run_segment_code(code: str) -> str:
    """Puts a tiered sync run segment code in its canonical TSRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSRS-"):
        return clean
    return f"TSRS-{clean.replace(' ', '-')}"


def tiered_sync_run_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
