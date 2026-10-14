"""Adaptive sync run reviews: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveSyncRunReviewStatus(StrEnum):
    """Where a adaptive sync run review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveSyncRunReview:
    """A adaptive sync run review as the sync run team keeps it."""

    code: str
    name: str
    accuracy: float
    floor_value: float
    segment: str
    status: AdaptiveSyncRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSyncRunReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSyncRunReviewStatus) -> bool:
        match self.status:
            case AdaptiveSyncRunReviewStatus.REQUESTED:
                match next_:
                    case AdaptiveSyncRunReviewStatus.EXPIRED:
                        return True
                return False
            case AdaptiveSyncRunReviewStatus.GRANTED:
                match next_:
                    case AdaptiveSyncRunReviewStatus.REVOKED | AdaptiveSyncRunReviewStatus.EXPIRED:
                        return True
                return False
            case AdaptiveSyncRunReviewStatus.REVOKED:
                match next_:
                    case AdaptiveSyncRunReviewStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSyncRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive sync run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive sync run review'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.accuracy + self.floor_value, 2)

    def copy(self) -> AdaptiveSyncRunReview:
        return AdaptiveSyncRunReview(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_sync_run_review(code: str, name: str) -> AdaptiveSyncRunReview:
    """Starts a adaptive sync run review in status requested."""
    return AdaptiveSyncRunReview(
        code=code,
        name=name,
        accuracy=0.0,
        floor_value=0.0,
        segment="",
        status=AdaptiveSyncRunReviewStatus.REQUESTED,
    )


class AdaptiveSyncRunReviewStore(Protocol):
    """Keeps adaptive sync run reviews by code."""

    def find(self, code: str) -> AdaptiveSyncRunReview | None: ...

    def save(self, item: AdaptiveSyncRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSyncRunReview]: ...


@dataclass
class MemoryAdaptiveSyncRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSyncRunReview]
    order: list[str]

    def find(self, code: str) -> AdaptiveSyncRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSyncRunReview) -> None:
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

    def list(self) -> list[AdaptiveSyncRunReview]:
        out: list[AdaptiveSyncRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_sync_run_review_store() -> AdaptiveSyncRunReviewStore:
    return MemoryAdaptiveSyncRunReviewStore(items={}, order=[])


@dataclass
class CachedAdaptiveSyncRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSyncRunReviewStore
    entries: dict[str, AdaptiveSyncRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSyncRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSyncRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSyncRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSyncRunReview]:
        return self.inner.list()


def new_cached_adaptive_sync_run_review_store(
    inner: MemoryAdaptiveSyncRunReviewStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSyncRunReviewStore:
    return CachedAdaptiveSyncRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSyncRunReviewQuery:
    """Selects adaptive sync run reviews. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSyncRunReview) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSyncRunReview]) -> list[AdaptiveSyncRunReview]:
        matched: list[AdaptiveSyncRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_sync_run_reviews(
    store: AdaptiveSyncRunReviewStore,
    query: AdaptiveSyncRunReviewQuery,
) -> list[AdaptiveSyncRunReview]:
    return query.apply(store.list())


@dataclass
class AdaptiveSyncRunReviewView:
    """How screens and exports show a adaptive sync run review."""

    code_text: str
    name_text: str
    accuracy_text: str
    floor_value: str
    segment_text: str
    status_label: str


def to_adaptive_sync_run_review_view(item: AdaptiveSyncRunReview) -> AdaptiveSyncRunReviewView:
    return AdaptiveSyncRunReviewView(
        code_text=item.code,
        name_text=item.name,
        accuracy_text=format(item.accuracy, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        segment_text=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_sync_run_review_views(items: list[AdaptiveSyncRunReview]) -> list[AdaptiveSyncRunReviewView]:
    views: list[AdaptiveSyncRunReviewView] = []
    for item in items:
        views.append(to_adaptive_sync_run_review_view(item))
    return views


def sum_adaptive_sync_run_review_view(view: AdaptiveSyncRunReviewView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_accuracy + parsed_floor_value


def normalize_adaptive_sync_run_review_code(code: str) -> str:
    """Puts a adaptive sync run review code in its canonical ASRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASRR-"):
        return clean
    return f"ASRR-{clean.replace(' ', '-')}"


def classify_adaptive_sync_run_review(score: float) -> str:
    """Names the band a adaptive sync run review score falls in."""
    if score < 4.6:
        return "ok"
    if score < 88.5:
        return "minimal"
    return "high"


def probe_adaptive_sync_run_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-sync-run-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
