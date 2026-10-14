"""Feature view batches: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FeatureViewBatchStatus(StrEnum):
    """Where a feature view batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FeatureViewBatch:
    """A feature view batch. Its code is unique within a tenant."""

    code: str
    title: str
    external_ref: str
    batch_size: int
    updated_at: int
    window_days: int
    expires_at: int
    discount: float
    model_id: str
    margin: float
    floor_value: float
    status: FeatureViewBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FeatureViewBatchStatus) -> bool:
        match self.status:
            case FeatureViewBatchStatus.PROPOSED:
                match next_:
                    case FeatureViewBatchStatus.WITHDRAWN:
                        return True
                return False
            case FeatureViewBatchStatus.APPROVED:
                match next_:
                    case FeatureViewBatchStatus.REJECTED | FeatureViewBatchStatus.WITHDRAWN:
                        return True
                return False
            case FeatureViewBatchStatus.REJECTED:
                match next_:
                    case FeatureViewBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'feature view batch'} {self.code}"

    def projected_load(self) -> float:
        return round(self.floor_value - self.discount, 2)

    def copy(self) -> FeatureViewBatch:
        return FeatureViewBatch(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            window_days=self.window_days,
            expires_at=self.expires_at,
            discount=self.discount,
            model_id=self.model_id,
            margin=self.margin,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_batch(code: str, title: str) -> FeatureViewBatch:
    """Starts a feature view batch in status proposed."""
    return FeatureViewBatch(
        code=code,
        title=title,
        external_ref="",
        batch_size=0,
        updated_at=0,
        window_days=0,
        expires_at=0,
        discount=0.0,
        model_id="",
        margin=0.0,
        floor_value=0.0,
        status=FeatureViewBatchStatus.PROPOSED,
    )


class FeatureViewBatchStore(Protocol):
    """Keeps feature view batches by code."""

    def find(self, code: str) -> FeatureViewBatch | None: ...

    def save(self, item: FeatureViewBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewBatch]: ...


@dataclass
class MemoryFeatureViewBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewBatch]
    order: list[str]

    def find(self, code: str) -> FeatureViewBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewBatch) -> None:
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

    def list(self) -> list[FeatureViewBatch]:
        out: list[FeatureViewBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_batch_store() -> FeatureViewBatchStore:
    return MemoryFeatureViewBatchStore(items={}, order=[])


@dataclass
class CachedFeatureViewBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewBatchStore
    entries: dict[str, FeatureViewBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewBatch]:
        return self.inner.list()


def new_cached_feature_view_batch_store(
    inner: MemoryFeatureViewBatchStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewBatchStore:
    return CachedFeatureViewBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewBatchQuery:
    """Selects feature view batches. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewBatch]) -> list[FeatureViewBatch]:
        matched: list[FeatureViewBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_batches(store: FeatureViewBatchStore, query: FeatureViewBatchQuery) -> list[FeatureViewBatch]:
    return query.apply(store.list())


@dataclass
class FeatureViewBatchView:
    """How screens and exports show a feature view batch."""

    code: str
    title: str
    external_ref: str
    batch_size_text: str
    updated_at: str
    window_days: str
    expires_at: str
    discount_text: str
    model_id: str
    margin: str
    floor_value: str
    status_label: str


def to_feature_view_batch_view(item: FeatureViewBatch) -> FeatureViewBatchView:
    return FeatureViewBatchView(
        code=item.code,
        title=item.title,
        external_ref=truncate(item.external_ref, 80),
        batch_size_text=str(item.batch_size),
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        expires_at=str(item.expires_at),
        discount_text=format(item.discount, ".2f"),
        model_id=item.model_id,
        margin=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_batch_views(items: list[FeatureViewBatch]) -> list[FeatureViewBatchView]:
    views: list[FeatureViewBatchView] = []
    for item in items:
        views.append(to_feature_view_batch_view(item))
    return views


def sum_feature_view_batch_view(view: FeatureViewBatchView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_updated_at = int(view.updated_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_batch_size) + float(parsed_updated_at) + float(parsed_window_days)


def feature_view_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_feature_view_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def feature_view_batch_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_feature_view_batch(score: float) -> str:
    """Names the band a feature view batch score falls in."""
    if score < 36.3:
        return "critical"
    if score < 50.5:
        return "watch"
    return "elevated"
