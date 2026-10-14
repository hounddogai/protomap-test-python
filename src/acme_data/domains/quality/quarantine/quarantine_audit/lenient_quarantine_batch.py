"""Lenient quarantine batches: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.draft.lenient_profile_snapshot import (
    LenientProfileSnapshot,
    lenient_profile_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientQuarantineBatchStatus(StrEnum):
    """Where a lenient quarantine batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientQuarantineBatch:
    """A lenient quarantine batch. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    ends_at: int
    capacity: int
    minimum: float
    checksum: str
    schema_version: int
    ceiling: float
    feature_name: str
    visible: bool
    status: LenientQuarantineBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQuarantineBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientQuarantineBatchStatus) -> bool:
        match self.status:
            case LenientQuarantineBatchStatus.PROPOSED:
                return next_ == LenientQuarantineBatchStatus.WITHDRAWN
            case LenientQuarantineBatchStatus.APPROVED:
                match next_:
                    case LenientQuarantineBatchStatus.WITHDRAWN:
                        return True
                return False
            case LenientQuarantineBatchStatus.REJECTED:
                return next_ == LenientQuarantineBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientQuarantineBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient quarantine batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.minimum * float(self.capacity), 2)

    def copy(self) -> LenientQuarantineBatch:
        return LenientQuarantineBatch(
            code=self.code,
            name=self.name,
            country=self.country,
            ends_at=self.ends_at,
            capacity=self.capacity,
            minimum=self.minimum,
            checksum=self.checksum,
            schema_version=self.schema_version,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_quarantine_batch(code: str, name: str) -> LenientQuarantineBatch:
    """Starts a lenient quarantine batch in status proposed."""
    return LenientQuarantineBatch(
        code=code,
        name=name,
        country="",
        ends_at=0,
        capacity=0,
        minimum=0.0,
        checksum="",
        schema_version=0,
        ceiling=0.0,
        feature_name="",
        visible=False,
        status=LenientQuarantineBatchStatus.PROPOSED,
    )


class LenientQuarantineBatchStore(Protocol):
    """Keeps lenient quarantine batches by code."""

    def find(self, code: str) -> LenientQuarantineBatch | None: ...

    def save(self, item: LenientQuarantineBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQuarantineBatch]: ...


@dataclass
class MemoryLenientQuarantineBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQuarantineBatch]
    order: list[str]

    def find(self, code: str) -> LenientQuarantineBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQuarantineBatch) -> None:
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

    def list(self) -> list[LenientQuarantineBatch]:
        out: list[LenientQuarantineBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_quarantine_batch_store() -> LenientQuarantineBatchStore:
    return MemoryLenientQuarantineBatchStore(items={}, order=[])


@dataclass
class CachedLenientQuarantineBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQuarantineBatchStore
    entries: dict[str, LenientQuarantineBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQuarantineBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQuarantineBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQuarantineBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQuarantineBatch]:
        return self.inner.list()


def new_cached_lenient_quarantine_batch_store(
    inner: MemoryLenientQuarantineBatchStore,
    ttl: int,
    clock: Clock,
) -> LenientQuarantineBatchStore:
    return CachedLenientQuarantineBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQuarantineBatchQuery:
    """Selects lenient quarantine batches. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQuarantineBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQuarantineBatch]) -> list[LenientQuarantineBatch]:
        matched: list[LenientQuarantineBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_quarantine_batches(
    store: LenientQuarantineBatchStore,
    query: LenientQuarantineBatchQuery,
) -> list[LenientQuarantineBatch]:
    return query.apply(store.list())


@dataclass
class LenientQuarantineBatchView:
    """How screens and exports show a lenient quarantine batch."""

    code: str
    name: str
    country_text: str
    ends_at: str
    capacity: str
    minimum: str
    checksum: str
    schema_version: str
    ceiling: str
    feature_name_text: str
    visible_text: str
    status_label: str


def to_lenient_quarantine_batch_view(item: LenientQuarantineBatch) -> LenientQuarantineBatchView:
    return LenientQuarantineBatchView(
        code=truncate(item.code, 40),
        name=item.name,
        country_text=item.country,
        ends_at=str(item.ends_at),
        capacity=str(item.capacity),
        minimum=format(item.minimum, ".2f"),
        checksum=truncate(item.checksum, 40),
        schema_version=str(item.schema_version),
        ceiling=format(item.ceiling, ".2f"),
        feature_name_text=truncate(item.feature_name, 80),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_quarantine_batch_views(items: list[LenientQuarantineBatch]) -> list[LenientQuarantineBatchView]:
    views: list[LenientQuarantineBatchView] = []
    for item in items:
        views.append(to_lenient_quarantine_batch_view(item))
    return views


def sum_lenient_quarantine_batch_view(view: LenientQuarantineBatchView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity)
    parsed_minimum = float(view.minimum)
    return float(parsed_ends_at) + float(parsed_capacity) + parsed_minimum


def probe_lenient_quarantine_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-quarantine-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_quarantine_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def lenient_quarantine_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_profile_snapshots_for_batch(items: list[LenientProfileSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_lenient_quarantine_batches_from_snapshot(
    items: list[LenientProfileSnapshot],
) -> list[LenientQuarantineBatch]:
    out: list[LenientQuarantineBatch] = []
    for item in items:
        derived = new_lenient_quarantine_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_lenient_quarantine_batch(item: LenientQuarantineBatch) -> float:
    return lenient_profile_snapshot_weight(7, True)
