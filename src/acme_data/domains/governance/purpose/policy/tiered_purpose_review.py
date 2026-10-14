"""Tiered purpose reviews: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class TieredPurposeReviewStatus(StrEnum):
    """Where a tiered purpose review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredPurposeReview:
    """The record of a tiered purpose review and its current status."""

    code: str
    label: str
    pinned: bool
    external_ref: str
    country: str
    quantity: int
    status: TieredPurposeReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPurposeReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredPurposeReviewStatus) -> bool:
        match self.status:
            case TieredPurposeReviewStatus.NEW:
                return next_ == TieredPurposeReviewStatus.DONE or next_ == TieredPurposeReviewStatus.FAILED
            case TieredPurposeReviewStatus.QUEUED:
                match next_:
                    case TieredPurposeReviewStatus.DONE | TieredPurposeReviewStatus.FAILED:
                        return True
                return False
            case TieredPurposeReviewStatus.RUNNING:
                return next_ == TieredPurposeReviewStatus.FAILED
            case TieredPurposeReviewStatus.DONE:
                match next_:
                    case TieredPurposeReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredPurposeReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered purpose review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered purpose review'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> TieredPurposeReview:
        return TieredPurposeReview(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            external_ref=self.external_ref,
            country=self.country,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_purpose_review(code: str, label: str) -> TieredPurposeReview:
    """Starts a tiered purpose review in status new."""
    return TieredPurposeReview(
        code=code,
        label=label,
        pinned=False,
        external_ref="",
        country="",
        quantity=0,
        status=TieredPurposeReviewStatus.NEW,
    )


class TieredPurposeReviewStore(Protocol):
    """Keeps tiered purpose reviews by code."""

    def find(self, code: str) -> TieredPurposeReview | None: ...

    def save(self, item: TieredPurposeReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPurposeReview]: ...


@dataclass
class MemoryTieredPurposeReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPurposeReview]
    order: list[str]

    def find(self, code: str) -> TieredPurposeReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPurposeReview) -> None:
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

    def list(self) -> list[TieredPurposeReview]:
        out: list[TieredPurposeReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_purpose_review_store() -> TieredPurposeReviewStore:
    return MemoryTieredPurposeReviewStore(items={}, order=[])


@dataclass
class CachedTieredPurposeReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPurposeReviewStore
    entries: dict[str, TieredPurposeReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPurposeReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPurposeReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPurposeReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPurposeReview]:
        return self.inner.list()


def new_cached_tiered_purpose_review_store(
    inner: MemoryTieredPurposeReviewStore,
    ttl: int,
    clock: Clock,
) -> TieredPurposeReviewStore:
    return CachedTieredPurposeReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPurposeReviewQuery:
    """Selects tiered purpose reviews. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPurposeReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPurposeReview]) -> list[TieredPurposeReview]:
        matched: list[TieredPurposeReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_purpose_reviews(
    store: TieredPurposeReviewStore,
    query: TieredPurposeReviewQuery,
) -> list[TieredPurposeReview]:
    return query.apply(store.list())


def classify_tiered_purpose_review(score: float) -> str:
    """Names the band a tiered purpose review score falls in."""
    if score < 2.9:
        return "watch"
    if score < 19.0:
        return "ok"
    if score < 84.5:
        return "medium"
    return "low"


def tiered_purpose_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6584.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6584.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_purpose_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
