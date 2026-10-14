"""Connector batches: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConnectorBatchStatus(StrEnum):
    """Where a connector batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorBatch:
    """A connector batch. Its code is unique within a tenant."""

    code: str
    name: str
    channel: str
    accuracy: float
    country: str
    locale: str
    source: str
    ends_at: int
    status: ConnectorBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorBatchStatus) -> bool:
        match self.status:
            case ConnectorBatchStatus.OPEN:
                match next_:
                    case ConnectorBatchStatus.IN_REVIEW | ConnectorBatchStatus.ARCHIVED:
                        return True
                return False
            case ConnectorBatchStatus.IN_REVIEW:
                match next_:
                    case ConnectorBatchStatus.RESOLVED:
                        return True
                return False
            case ConnectorBatchStatus.RESOLVED:
                return next_ == ConnectorBatchStatus.ARCHIVED
            case ConnectorBatchStatus.REOPENED:
                match next_:
                    case ConnectorBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.accuracy - float(self.ends_at), 2)

    def copy(self) -> ConnectorBatch:
        return ConnectorBatch(
            code=self.code,
            name=self.name,
            channel=self.channel,
            accuracy=self.accuracy,
            country=self.country,
            locale=self.locale,
            source=self.source,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_connector_batch(code: str, name: str) -> ConnectorBatch:
    """Starts a connector batch in status open."""
    return ConnectorBatch(
        code=code,
        name=name,
        channel="",
        accuracy=0.0,
        country="",
        locale="",
        source="",
        ends_at=0,
        status=ConnectorBatchStatus.OPEN,
    )


class ConnectorBatchStore(Protocol):
    """Keeps connector batches by code."""

    def find(self, code: str) -> ConnectorBatch | None: ...

    def save(self, item: ConnectorBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorBatch]: ...


@dataclass
class MemoryConnectorBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorBatch]
    order: list[str]

    def find(self, code: str) -> ConnectorBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorBatch) -> None:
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

    def list(self) -> list[ConnectorBatch]:
        out: list[ConnectorBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_batch_store() -> ConnectorBatchStore:
    return MemoryConnectorBatchStore(items={}, order=[])


@dataclass
class CachedConnectorBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorBatchStore
    entries: dict[str, ConnectorBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorBatch]:
        return self.inner.list()


def new_cached_connector_batch_store(
    inner: MemoryConnectorBatchStore,
    ttl: int,
    clock: Clock,
) -> ConnectorBatchStore:
    return CachedConnectorBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorBatchQuery:
    """Selects connector batches. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorBatch]) -> list[ConnectorBatch]:
        matched: list[ConnectorBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_batches(store: ConnectorBatchStore, query: ConnectorBatchQuery) -> list[ConnectorBatch]:
    return query.apply(store.list())


@dataclass
class ConnectorBatchView:
    """How screens and exports show a connector batch."""

    code_text: str
    name: str
    channel: str
    accuracy_text: str
    country: str
    locale_text: str
    source_text: str
    ends_at: str
    status_label: str


def to_connector_batch_view(item: ConnectorBatch) -> ConnectorBatchView:
    return ConnectorBatchView(
        code_text=item.code,
        name=item.name,
        channel=item.channel,
        accuracy_text=format(item.accuracy, ".2f"),
        country=truncate(item.country, 120),
        locale_text=item.locale,
        source_text=item.source,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_connector_batch_views(items: list[ConnectorBatch]) -> list[ConnectorBatchView]:
    views: list[ConnectorBatchView] = []
    for item in items:
        views.append(to_connector_batch_view(item))
    return views


def sum_connector_batch_view(view: ConnectorBatchView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_accuracy + float(parsed_ends_at)


def normalize_connector_batch_code(code: str) -> str:
    """Puts a connector batch code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def probe_connector_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
