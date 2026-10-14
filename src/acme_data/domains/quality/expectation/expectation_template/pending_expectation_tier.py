"""Pending expectation tiers: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PendingExpectationTierStatus(StrEnum):
    """Where a pending expectation tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingExpectationTier:
    """A pending expectation tier as the expectation team keeps it."""

    code: str
    title: str
    sample_rate: float
    budget: float
    archived: bool
    margin: float
    phone: str
    schema_version: int
    status: PendingExpectationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExpectationTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingExpectationTierStatus) -> bool:
        match self.status:
            case PendingExpectationTierStatus.DRAFT:
                match next_:
                    case PendingExpectationTierStatus.ACTIVE | PendingExpectationTierStatus.CLOSED:
                        return True
                return False
            case PendingExpectationTierStatus.PENDING:
                return next_ == PendingExpectationTierStatus.CLOSED
            case PendingExpectationTierStatus.ACTIVE:
                return next_ == PendingExpectationTierStatus.SUSPENDED
            case PendingExpectationTierStatus.SUSPENDED:
                return next_ == PendingExpectationTierStatus.CLOSED
        return False

    def move_to(self, next_: PendingExpectationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending expectation tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) * self.margin, 2)

    def copy(self) -> PendingExpectationTier:
        return PendingExpectationTier(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            budget=self.budget,
            archived=self.archived,
            margin=self.margin,
            phone=self.phone,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_expectation_tier(code: str, title: str) -> PendingExpectationTier:
    """Starts a pending expectation tier in status draft."""
    return PendingExpectationTier(
        code=code,
        title=title,
        sample_rate=0.0,
        budget=0.0,
        archived=False,
        margin=0.0,
        phone="",
        schema_version=0,
        status=PendingExpectationTierStatus.DRAFT,
    )


class PendingExpectationTierStore(Protocol):
    """Keeps pending expectation tiers by code."""

    def find(self, code: str) -> PendingExpectationTier | None: ...

    def save(self, item: PendingExpectationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExpectationTier]: ...


@dataclass
class MemoryPendingExpectationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExpectationTier]
    order: list[str]

    def find(self, code: str) -> PendingExpectationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExpectationTier) -> None:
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

    def list(self) -> list[PendingExpectationTier]:
        out: list[PendingExpectationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_expectation_tier_store() -> PendingExpectationTierStore:
    return MemoryPendingExpectationTierStore(items={}, order=[])


@dataclass
class CachedPendingExpectationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExpectationTierStore
    entries: dict[str, PendingExpectationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExpectationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExpectationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExpectationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExpectationTier]:
        return self.inner.list()


def new_cached_pending_expectation_tier_store(
    inner: MemoryPendingExpectationTierStore,
    ttl: int,
    clock: Clock,
) -> PendingExpectationTierStore:
    return CachedPendingExpectationTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExpectationTierQuery:
    """Selects pending expectation tiers. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExpectationTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExpectationTier]) -> list[PendingExpectationTier]:
        matched: list[PendingExpectationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_expectation_tiers(
    store: PendingExpectationTierStore,
    query: PendingExpectationTierQuery,
) -> list[PendingExpectationTier]:
    return query.apply(store.list())


@dataclass
class PendingExpectationTierView:
    """How screens and exports show a pending expectation tier."""

    code_text: str
    title_text: str
    sample_rate: str
    budget: str
    archived: str
    margin: str
    phone: str
    schema_version: str
    status_label: str


def to_pending_expectation_tier_view(item: PendingExpectationTier) -> PendingExpectationTierView:
    return PendingExpectationTierView(
        code_text=item.code,
        title_text=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        budget=format(item.budget, ".2f"),
        archived=f"{item.archived}",
        margin=format(item.margin, ".2f"),
        phone=truncate(item.phone, 120),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_expectation_tier_views(items: list[PendingExpectationTier]) -> list[PendingExpectationTierView]:
    views: list[PendingExpectationTierView] = []
    for item in items:
        views.append(to_pending_expectation_tier_view(item))
    return views


def sum_pending_expectation_tier_view(view: PendingExpectationTierView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget)
    parsed_margin = float(view.margin)
    return parsed_sample_rate + parsed_budget + parsed_margin


def normalize_pending_expectation_tier_code(code: str) -> str:
    """Puts a pending expectation tier code in its canonical PET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PET-"):
        return clean
    return f"PET-{clean.replace(' ', '-')}"


def pending_expectation_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def pending_expectation_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_expectation_tier(score: float) -> str:
    """Names the band a pending expectation tier score falls in."""
    if score < 2.7:
        return "watch"
    if score < 13.4:
        return "minimal"
    if score < 36.6:
        return "elevated"
    return "ok"
