"""Access request drafts: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestDraftStatus(StrEnum):
    """Where a access request draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AccessRequestDraft:
    """A access request draft. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    bytes_scanned: int
    ceiling: float
    phone: str
    expires_at: int
    column: str
    window_days: int
    notes: str
    rate: float
    status: AccessRequestDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestDraftStatus) -> bool:
        match self.status:
            case AccessRequestDraftStatus.REQUESTED:
                match next_:
                    case AccessRequestDraftStatus.EXPIRED:
                        return True
                return False
            case AccessRequestDraftStatus.GRANTED:
                match next_:
                    case AccessRequestDraftStatus.REVOKED | AccessRequestDraftStatus.EXPIRED:
                        return True
                return False
            case AccessRequestDraftStatus.REVOKED:
                return next_ == AccessRequestDraftStatus.EXPIRED
        return False

    def move_to(self, next_: AccessRequestDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) + self.ceiling, 2)

    def copy(self) -> AccessRequestDraft:
        return AccessRequestDraft(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            phone=self.phone,
            expires_at=self.expires_at,
            column=self.column,
            window_days=self.window_days,
            notes=self.notes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_draft(code: str, title: str) -> AccessRequestDraft:
    """Starts a access request draft in status requested."""
    return AccessRequestDraft(
        code=code,
        title=title,
        threshold=0.0,
        bytes_scanned=0,
        ceiling=0.0,
        phone="",
        expires_at=0,
        column="",
        window_days=0,
        notes="",
        rate=0.0,
        status=AccessRequestDraftStatus.REQUESTED,
    )


class AccessRequestDraftStore(Protocol):
    """Keeps access request drafts by code."""

    def find(self, code: str) -> AccessRequestDraft | None: ...

    def save(self, item: AccessRequestDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestDraft]: ...


@dataclass
class MemoryAccessRequestDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestDraft]
    order: list[str]

    def find(self, code: str) -> AccessRequestDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestDraft) -> None:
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

    def list(self) -> list[AccessRequestDraft]:
        out: list[AccessRequestDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_draft_store() -> AccessRequestDraftStore:
    return MemoryAccessRequestDraftStore(items={}, order=[])


@dataclass
class CachedAccessRequestDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestDraftStore
    entries: dict[str, AccessRequestDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestDraft]:
        return self.inner.list()


def new_cached_access_request_draft_store(
    inner: MemoryAccessRequestDraftStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestDraftStore:
    return CachedAccessRequestDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestDraftQuery:
    """Selects access request drafts. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestDraft]) -> list[AccessRequestDraft]:
        matched: list[AccessRequestDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_drafts(
    store: AccessRequestDraftStore,
    query: AccessRequestDraftQuery,
) -> list[AccessRequestDraft]:
    return query.apply(store.list())


@dataclass
class AccessRequestDraftView:
    """How screens and exports show a access request draft."""

    code: str
    title: str
    threshold: str
    bytes_scanned: str
    ceiling: str
    phone: str
    expires_at: str
    column: str
    window_days: str
    notes: str
    rate: str
    status_label: str


def to_access_request_draft_view(item: AccessRequestDraft) -> AccessRequestDraftView:
    return AccessRequestDraftView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        ceiling=format(item.ceiling, ".2f"),
        phone=truncate(item.phone, 40),
        expires_at=str(item.expires_at),
        column=truncate(item.column, 120),
        window_days=str(item.window_days),
        notes=item.notes,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_draft_views(items: list[AccessRequestDraft]) -> list[AccessRequestDraftView]:
    views: list[AccessRequestDraftView] = []
    for item in items:
        views.append(to_access_request_draft_view(item))
    return views


def sum_access_request_draft_view(view: AccessRequestDraftView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ceiling = float(view.ceiling)
    return parsed_threshold + float(parsed_bytes_scanned) + parsed_ceiling


@dataclass
class AccessRequestDraftReport:
    """Totals of access request drafts by title."""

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


def build_access_request_draft_report(
    title: str,
    items: list[AccessRequestDraft],
    clock: Clock,
) -> AccessRequestDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_access_request_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54325.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54325.0:
            break
        spent += amount
        accepted += 1
    return accepted


def access_request_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
