"""Legacy domain requests: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyDomainRequestStatus(StrEnum):
    """Where a legacy domain request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyDomainRequest:
    """The record of a legacy domain request and its current status."""

    code: str
    title: str
    discount: float
    expires_at: int
    checksum: str
    summary: str
    maximum: float
    threshold: float
    priority: int
    status: LegacyDomainRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainRequestStatus) -> bool:
        match self.status:
            case LegacyDomainRequestStatus.OPEN:
                return next_ == LegacyDomainRequestStatus.ARCHIVED
            case LegacyDomainRequestStatus.IN_REVIEW:
                return next_ == LegacyDomainRequestStatus.REOPENED or next_ == LegacyDomainRequestStatus.ARCHIVED
            case LegacyDomainRequestStatus.RESOLVED:
                return next_ == LegacyDomainRequestStatus.REOPENED
            case LegacyDomainRequestStatus.REOPENED:
                match next_:
                    case LegacyDomainRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDomainRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy domain request'} {self.code}"

    def effective_total(self) -> float:
        return round(self.maximum + self.discount, 2)

    def copy(self) -> LegacyDomainRequest:
        return LegacyDomainRequest(
            code=self.code,
            title=self.title,
            discount=self.discount,
            expires_at=self.expires_at,
            checksum=self.checksum,
            summary=self.summary,
            maximum=self.maximum,
            threshold=self.threshold,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_domain_request(code: str, title: str) -> LegacyDomainRequest:
    """Starts a legacy domain request in status open."""
    return LegacyDomainRequest(
        code=code,
        title=title,
        discount=0.0,
        expires_at=0,
        checksum="",
        summary="",
        maximum=0.0,
        threshold=0.0,
        priority=0,
        status=LegacyDomainRequestStatus.OPEN,
    )


class LegacyDomainRequestStore(Protocol):
    """Keeps legacy domain requests by code."""

    def find(self, code: str) -> LegacyDomainRequest | None: ...

    def save(self, item: LegacyDomainRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainRequest]: ...


@dataclass
class MemoryLegacyDomainRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainRequest]
    order: list[str]

    def find(self, code: str) -> LegacyDomainRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainRequest) -> None:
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

    def list(self) -> list[LegacyDomainRequest]:
        out: list[LegacyDomainRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_request_store() -> LegacyDomainRequestStore:
    return MemoryLegacyDomainRequestStore(items={}, order=[])


@dataclass
class CachedLegacyDomainRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainRequestStore
    entries: dict[str, LegacyDomainRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainRequest]:
        return self.inner.list()


def new_cached_legacy_domain_request_store(
    inner: MemoryLegacyDomainRequestStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainRequestStore:
    return CachedLegacyDomainRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDomainRequestQuery:
    """Selects legacy domain requests. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainRequest]) -> list[LegacyDomainRequest]:
        matched: list[LegacyDomainRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_requests(
    store: LegacyDomainRequestStore,
    query: LegacyDomainRequestQuery,
) -> list[LegacyDomainRequest]:
    return query.apply(store.list())


@dataclass
class LegacyDomainRequestReport:
    """Totals of legacy domain requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_legacy_domain_request_report(
    title: str,
    items: list[LegacyDomainRequest],
    clock: Clock,
) -> LegacyDomainRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyDomainRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_domain_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def legacy_domain_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92948.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92948.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_legacy_domain_request_code(code: str) -> str:
    """Puts a legacy domain request code in its canonical LDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDR-"):
        return clean
    return f"LDR-{clean.replace(' ', '-')}"
