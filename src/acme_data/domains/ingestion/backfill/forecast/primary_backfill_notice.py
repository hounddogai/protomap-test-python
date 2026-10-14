"""Primary backfill notices: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryBackfillNoticeStatus(StrEnum):
    """Where a primary backfill notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryBackfillNotice:
    """A primary backfill notice. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    bytes_scanned: int
    region: str
    attempts: int
    phone: str
    status: PrimaryBackfillNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBackfillNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBackfillNoticeStatus) -> bool:
        match self.status:
            case PrimaryBackfillNoticeStatus.CREATED:
                return next_ == PrimaryBackfillNoticeStatus.VALIDATED or next_ == PrimaryBackfillNoticeStatus.RETIRED
            case PrimaryBackfillNoticeStatus.VALIDATED:
                return next_ == PrimaryBackfillNoticeStatus.PUBLISHED or next_ == PrimaryBackfillNoticeStatus.RETIRED
            case PrimaryBackfillNoticeStatus.PUBLISHED:
                match next_:
                    case PrimaryBackfillNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBackfillNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary backfill notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.attempts), 2)

    def copy(self) -> PrimaryBackfillNotice:
        return PrimaryBackfillNotice(
            code=self.code,
            label=self.label,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            attempts=self.attempts,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_backfill_notice(code: str, label: str) -> PrimaryBackfillNotice:
    """Starts a primary backfill notice in status created."""
    return PrimaryBackfillNotice(
        code=code,
        label=label,
        column="",
        bytes_scanned=0,
        region="",
        attempts=0,
        phone="",
        status=PrimaryBackfillNoticeStatus.CREATED,
    )


class PrimaryBackfillNoticeStore(Protocol):
    """Keeps primary backfill notices by code."""

    def find(self, code: str) -> PrimaryBackfillNotice | None: ...

    def save(self, item: PrimaryBackfillNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBackfillNotice]: ...


@dataclass
class MemoryPrimaryBackfillNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBackfillNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryBackfillNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBackfillNotice) -> None:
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

    def list(self) -> list[PrimaryBackfillNotice]:
        out: list[PrimaryBackfillNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_backfill_notice_store() -> PrimaryBackfillNoticeStore:
    return MemoryPrimaryBackfillNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryBackfillNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBackfillNoticeStore
    entries: dict[str, PrimaryBackfillNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBackfillNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBackfillNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBackfillNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBackfillNotice]:
        return self.inner.list()


def new_cached_primary_backfill_notice_store(
    inner: MemoryPrimaryBackfillNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBackfillNoticeStore:
    return CachedPrimaryBackfillNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBackfillNoticeQuery:
    """Selects primary backfill notices. Empty fields match all."""

    region: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBackfillNotice) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBackfillNotice]) -> list[PrimaryBackfillNotice]:
        matched: list[PrimaryBackfillNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_backfill_notices(
    store: PrimaryBackfillNoticeStore,
    query: PrimaryBackfillNoticeQuery,
) -> list[PrimaryBackfillNotice]:
    return query.apply(store.list())


def primary_backfill_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_primary_backfill_notice_code(code: str) -> str:
    """Puts a primary backfill notice code in its canonical PBN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PBN-"):
        return clean
    return f"PBN-{clean.replace(' ', '-')}"


def primary_backfill_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_backfill_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81999.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81999.0:
            break
        spent += amount
        accepted += 1
    return accepted
