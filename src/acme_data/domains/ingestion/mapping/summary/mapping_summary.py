"""Mapping summaries: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.window.connector_rule import connector_rule_weight
from acme_data.domains.ingestion.connector.window.lenient_connector_window import LenientConnectorWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MappingSummaryStatus(StrEnum):
    """Where a mapping summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MappingSummary:
    """The record of a mapping summary and its current status."""

    code: str
    name: str
    revision: int
    attempts: int
    schema_version: int
    unit: str
    quantity: int
    watermark: int
    weight: float
    partition: str
    segment: str
    status: MappingSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MappingSummaryStatus) -> bool:
        match self.status:
            case MappingSummaryStatus.IDLE:
                match next_:
                    case MappingSummaryStatus.READY:
                        return True
                return False
            case MappingSummaryStatus.WARMING:
                return next_ == MappingSummaryStatus.READY
            case MappingSummaryStatus.READY:
                match next_:
                    case MappingSummaryStatus.DRAINING | MappingSummaryStatus.STOPPED:
                        return True
                return False
            case MappingSummaryStatus.DRAINING:
                match next_:
                    case MappingSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) + float(self.quantity), 2)

    def copy(self) -> MappingSummary:
        return MappingSummary(
            code=self.code,
            name=self.name,
            revision=self.revision,
            attempts=self.attempts,
            schema_version=self.schema_version,
            unit=self.unit,
            quantity=self.quantity,
            watermark=self.watermark,
            weight=self.weight,
            partition=self.partition,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_mapping_summary(code: str, name: str) -> MappingSummary:
    """Starts a mapping summary in status idle."""
    return MappingSummary(
        code=code,
        name=name,
        revision=0,
        attempts=0,
        schema_version=0,
        unit="",
        quantity=0,
        watermark=0,
        weight=0.0,
        partition="",
        segment="",
        status=MappingSummaryStatus.IDLE,
    )


class MappingSummaryStore(Protocol):
    """Keeps mapping summaries by code."""

    def find(self, code: str) -> MappingSummary | None: ...

    def save(self, item: MappingSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingSummary]: ...


@dataclass
class MemoryMappingSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingSummary]
    order: list[str]

    def find(self, code: str) -> MappingSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingSummary) -> None:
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

    def list(self) -> list[MappingSummary]:
        out: list[MappingSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_summary_store() -> MappingSummaryStore:
    return MemoryMappingSummaryStore(items={}, order=[])


@dataclass
class CachedMappingSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingSummaryStore
    entries: dict[str, MappingSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingSummary]:
        return self.inner.list()


def new_cached_mapping_summary_store(
    inner: MemoryMappingSummaryStore,
    ttl: int,
    clock: Clock,
) -> MappingSummaryStore:
    return CachedMappingSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingSummaryQuery:
    """Selects mapping summaries. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingSummary]) -> list[MappingSummary]:
        matched: list[MappingSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_summaries(store: MappingSummaryStore, query: MappingSummaryQuery) -> list[MappingSummary]:
    return query.apply(store.list())


def mapping_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def mapping_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_lenient_connector_windows_for_summary(items: list[LenientConnectorWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_mapping_summaries_from_window(items: list[LenientConnectorWindow]) -> list[MappingSummary]:
    out: list[MappingSummary] = []
    for item in items:
        derived = new_mapping_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_mapping_summary(item: MappingSummary) -> float:
    return connector_rule_weight(4, True)
