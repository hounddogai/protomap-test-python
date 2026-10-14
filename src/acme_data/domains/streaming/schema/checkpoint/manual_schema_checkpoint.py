"""Manual schema checkpoints: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualSchemaCheckpointStatus(StrEnum):
    """Where a manual schema checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualSchemaCheckpoint:
    """The record of a manual schema checkpoint and its current status."""

    code: str
    title: str
    version: int
    owner_id: str
    job_id: str
    tags: list[str]
    name: str
    status: ManualSchemaCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSchemaCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualSchemaCheckpointStatus) -> bool:
        match self.status:
            case ManualSchemaCheckpointStatus.IDLE:
                match next_:
                    case ManualSchemaCheckpointStatus.READY | ManualSchemaCheckpointStatus.DRAINING:
                        return True
                return False
            case ManualSchemaCheckpointStatus.WARMING:
                match next_:
                    case ManualSchemaCheckpointStatus.READY | ManualSchemaCheckpointStatus.DRAINING:
                        return True
                return False
            case ManualSchemaCheckpointStatus.READY:
                match next_:
                    case ManualSchemaCheckpointStatus.DRAINING | ManualSchemaCheckpointStatus.STOPPED:
                        return True
                return False
            case ManualSchemaCheckpointStatus.DRAINING:
                match next_:
                    case ManualSchemaCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualSchemaCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schema checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'manual schema checkpoint'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> ManualSchemaCheckpoint:
        return ManualSchemaCheckpoint(
            code=self.code,
            title=self.title,
            version=self.version,
            owner_id=self.owner_id,
            job_id=self.job_id,
            tags=self.tags,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_schema_checkpoint(code: str, title: str) -> ManualSchemaCheckpoint:
    """Starts a manual schema checkpoint in status idle."""
    return ManualSchemaCheckpoint(
        code=code,
        title=title,
        version=0,
        owner_id="",
        job_id="",
        tags=[],
        name="",
        status=ManualSchemaCheckpointStatus.IDLE,
    )


class ManualSchemaCheckpointStore(Protocol):
    """Keeps manual schema checkpoints by code."""

    def find(self, code: str) -> ManualSchemaCheckpoint | None: ...

    def save(self, item: ManualSchemaCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSchemaCheckpoint]: ...


@dataclass
class MemoryManualSchemaCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSchemaCheckpoint]
    order: list[str]

    def find(self, code: str) -> ManualSchemaCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSchemaCheckpoint) -> None:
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

    def list(self) -> list[ManualSchemaCheckpoint]:
        out: list[ManualSchemaCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schema_checkpoint_store() -> ManualSchemaCheckpointStore:
    return MemoryManualSchemaCheckpointStore(items={}, order=[])


@dataclass
class CachedManualSchemaCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSchemaCheckpointStore
    entries: dict[str, ManualSchemaCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSchemaCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSchemaCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSchemaCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSchemaCheckpoint]:
        return self.inner.list()


def new_cached_manual_schema_checkpoint_store(
    inner: MemoryManualSchemaCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ManualSchemaCheckpointStore:
    return CachedManualSchemaCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSchemaCheckpointQuery:
    """Selects manual schema checkpoints. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSchemaCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSchemaCheckpoint]) -> list[ManualSchemaCheckpoint]:
        matched: list[ManualSchemaCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schema_checkpoints(
    store: ManualSchemaCheckpointStore,
    query: ManualSchemaCheckpointQuery,
) -> list[ManualSchemaCheckpoint]:
    return query.apply(store.list())


@dataclass
class ManualSchemaCheckpointView:
    """How screens and exports show a manual schema checkpoint."""

    code_text: str
    title_text: str
    version: str
    owner_id: str
    job_id: str
    name: str
    status_label: str


def to_manual_schema_checkpoint_view(item: ManualSchemaCheckpoint) -> ManualSchemaCheckpointView:
    return ManualSchemaCheckpointView(
        code_text=item.code,
        title_text=item.title,
        version=str(item.version),
        owner_id=item.owner_id,
        job_id=truncate(item.job_id, 80),
        name=truncate(item.name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_manual_schema_checkpoint_views(items: list[ManualSchemaCheckpoint]) -> list[ManualSchemaCheckpointView]:
    views: list[ManualSchemaCheckpointView] = []
    for item in items:
        views.append(to_manual_schema_checkpoint_view(item))
    return views


def sum_manual_schema_checkpoint_view(view: ManualSchemaCheckpointView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


def classify_manual_schema_checkpoint(score: float) -> str:
    """Names the band a manual schema checkpoint score falls in."""
    if score < 21.5:
        return "minimal"
    if score < 21.7:
        return "critical"
    if score < 92.4:
        return "ok"
    return "high"


def merge_manual_schema_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_schema_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
