"""Quarantine bundles: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantineBundleStatus(StrEnum):
    """Where a quarantine bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QuarantineBundle:
    """A quarantine bundle. Its code is unique within a tenant."""

    code: str
    name: str
    source: str
    owner_id: str
    batch_size: int
    freshness_hours: int
    notes: str
    schema_version: int
    segment: str
    archived: bool
    margin: float
    status: QuarantineBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QuarantineBundleStatus) -> bool:
        match self.status:
            case QuarantineBundleStatus.DRAFT:
                match next_:
                    case QuarantineBundleStatus.PENDING | QuarantineBundleStatus.CLOSED:
                        return True
                return False
            case QuarantineBundleStatus.PENDING:
                return next_ == QuarantineBundleStatus.ACTIVE or next_ == QuarantineBundleStatus.SUSPENDED
            case QuarantineBundleStatus.ACTIVE:
                match next_:
                    case QuarantineBundleStatus.SUSPENDED:
                        return True
                return False
            case QuarantineBundleStatus.SUSPENDED:
                return next_ == QuarantineBundleStatus.CLOSED
        return False

    def move_to(self, next_: QuarantineBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) + float(self.batch_size), 2)

    def copy(self) -> QuarantineBundle:
        return QuarantineBundle(
            code=self.code,
            name=self.name,
            source=self.source,
            owner_id=self.owner_id,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            schema_version=self.schema_version,
            segment=self.segment,
            archived=self.archived,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_quarantine_bundle(code: str, name: str) -> QuarantineBundle:
    """Starts a quarantine bundle in status draft."""
    return QuarantineBundle(
        code=code,
        name=name,
        source="",
        owner_id="",
        batch_size=0,
        freshness_hours=0,
        notes="",
        schema_version=0,
        segment="",
        archived=False,
        margin=0.0,
        status=QuarantineBundleStatus.DRAFT,
    )


class QuarantineBundleStore(Protocol):
    """Keeps quarantine bundles by code."""

    def find(self, code: str) -> QuarantineBundle | None: ...

    def save(self, item: QuarantineBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineBundle]: ...


@dataclass
class MemoryQuarantineBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineBundle]
    order: list[str]

    def find(self, code: str) -> QuarantineBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineBundle) -> None:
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

    def list(self) -> list[QuarantineBundle]:
        out: list[QuarantineBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_bundle_store() -> QuarantineBundleStore:
    return MemoryQuarantineBundleStore(items={}, order=[])


@dataclass
class CachedQuarantineBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineBundleStore
    entries: dict[str, QuarantineBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineBundle]:
        return self.inner.list()


def new_cached_quarantine_bundle_store(
    inner: MemoryQuarantineBundleStore,
    ttl: int,
    clock: Clock,
) -> QuarantineBundleStore:
    return CachedQuarantineBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineBundleQuery:
    """Selects quarantine bundles. Empty fields match all."""

    source: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineBundle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineBundle]) -> list[QuarantineBundle]:
        matched: list[QuarantineBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_bundles(store: QuarantineBundleStore, query: QuarantineBundleQuery) -> list[QuarantineBundle]:
    return query.apply(store.list())


@dataclass
class QuarantineBundleReport:
    """Totals of quarantine bundles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_quarantine_bundle_report(
    title: str,
    items: list[QuarantineBundle],
    clock: Clock,
) -> QuarantineBundleReport:
    groups: dict[str, list[QuarantineBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return QuarantineBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_quarantine_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_quarantine_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
