"""Tiered mapping exceptions: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredMappingExceptionStatus(StrEnum):
    """Where a tiered mapping exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredMappingException:
    """The record of a tiered mapping exception and its current status."""

    code: str
    label: str
    threshold: float
    bytes_scanned: int
    approved: bool
    status: TieredMappingExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingExceptionStatus) -> bool:
        match self.status:
            case TieredMappingExceptionStatus.CREATED:
                return next_ == TieredMappingExceptionStatus.PUBLISHED
            case TieredMappingExceptionStatus.VALIDATED:
                match next_:
                    case TieredMappingExceptionStatus.PUBLISHED:
                        return True
                return False
            case TieredMappingExceptionStatus.PUBLISHED:
                return next_ == TieredMappingExceptionStatus.RETIRED
        return False

    def move_to(self, next_: TieredMappingExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) + self.threshold, 2)

    def copy(self) -> TieredMappingException:
        return TieredMappingException(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_mapping_exception(code: str, label: str) -> TieredMappingException:
    """Starts a tiered mapping exception in status created."""
    return TieredMappingException(
        code=code,
        label=label,
        threshold=0.0,
        bytes_scanned=0,
        approved=False,
        status=TieredMappingExceptionStatus.CREATED,
    )


class TieredMappingExceptionStore(Protocol):
    """Keeps tiered mapping exceptions by code."""

    def find(self, code: str) -> TieredMappingException | None: ...

    def save(self, item: TieredMappingException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingException]: ...


@dataclass
class MemoryTieredMappingExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingException]
    order: list[str]

    def find(self, code: str) -> TieredMappingException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingException) -> None:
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

    def list(self) -> list[TieredMappingException]:
        out: list[TieredMappingException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_exception_store() -> TieredMappingExceptionStore:
    return MemoryTieredMappingExceptionStore(items={}, order=[])


@dataclass
class CachedTieredMappingExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingExceptionStore
    entries: dict[str, TieredMappingException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingException]:
        return self.inner.list()


def new_cached_tiered_mapping_exception_store(
    inner: MemoryTieredMappingExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingExceptionStore:
    return CachedTieredMappingExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingExceptionQuery:
    """Selects tiered mapping exceptions. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingException]) -> list[TieredMappingException]:
        matched: list[TieredMappingException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_exceptions(
    store: TieredMappingExceptionStore,
    query: TieredMappingExceptionQuery,
) -> list[TieredMappingException]:
    return query.apply(store.list())


@dataclass
class TieredMappingExceptionReport:
    """Totals of tiered mapping exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tiered_mapping_exception_report(
    title: str,
    items: list[TieredMappingException],
    clock: Clock,
) -> TieredMappingExceptionReport:
    groups: dict[str, list[TieredMappingException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredMappingException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return TieredMappingExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_mapping_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_mapping_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
