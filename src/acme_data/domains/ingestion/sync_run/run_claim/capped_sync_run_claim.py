"""Capped sync run claims: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CappedSyncRunClaimStatus(StrEnum):
    """Where a capped sync run claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedSyncRunClaim:
    """A capped sync run claim as the sync run team keeps it."""

    code: str
    label: str
    approved: bool
    accuracy: float
    archived: bool
    external_ref: str
    name: str
    amount: float
    expires_at: int
    model_id: str
    rate: float
    status: CappedSyncRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunClaimStatus) -> bool:
        match self.status:
            case CappedSyncRunClaimStatus.OPEN:
                return next_ == CappedSyncRunClaimStatus.REOPENED or next_ == CappedSyncRunClaimStatus.ARCHIVED
            case CappedSyncRunClaimStatus.IN_REVIEW:
                match next_:
                    case CappedSyncRunClaimStatus.ARCHIVED:
                        return True
                return False
            case CappedSyncRunClaimStatus.RESOLVED:
                match next_:
                    case CappedSyncRunClaimStatus.REOPENED:
                        return True
                return False
            case CappedSyncRunClaimStatus.REOPENED:
                return next_ == CappedSyncRunClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedSyncRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.amount - float(self.expires_at), 2)

    def copy(self) -> CappedSyncRunClaim:
        return CappedSyncRunClaim(
            code=self.code,
            label=self.label,
            approved=self.approved,
            accuracy=self.accuracy,
            archived=self.archived,
            external_ref=self.external_ref,
            name=self.name,
            amount=self.amount,
            expires_at=self.expires_at,
            model_id=self.model_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_sync_run_claim(code: str, label: str) -> CappedSyncRunClaim:
    """Starts a capped sync run claim in status open."""
    return CappedSyncRunClaim(
        code=code,
        label=label,
        approved=False,
        accuracy=0.0,
        archived=False,
        external_ref="",
        name="",
        amount=0.0,
        expires_at=0,
        model_id="",
        rate=0.0,
        status=CappedSyncRunClaimStatus.OPEN,
    )


class CappedSyncRunClaimStore(Protocol):
    """Keeps capped sync run claims by code."""

    def find(self, code: str) -> CappedSyncRunClaim | None: ...

    def save(self, item: CappedSyncRunClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSyncRunClaim]: ...


@dataclass
class MemoryCappedSyncRunClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSyncRunClaim]
    order: list[str]

    def find(self, code: str) -> CappedSyncRunClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSyncRunClaim) -> None:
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

    def list(self) -> list[CappedSyncRunClaim]:
        out: list[CappedSyncRunClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_sync_run_claim_store() -> CappedSyncRunClaimStore:
    return MemoryCappedSyncRunClaimStore(items={}, order=[])


@dataclass
class CachedCappedSyncRunClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSyncRunClaimStore
    entries: dict[str, CappedSyncRunClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSyncRunClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSyncRunClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSyncRunClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSyncRunClaim]:
        return self.inner.list()


def new_cached_capped_sync_run_claim_store(
    inner: MemoryCappedSyncRunClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedSyncRunClaimStore:
    return CachedCappedSyncRunClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSyncRunClaimQuery:
    """Selects capped sync run claims. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSyncRunClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSyncRunClaim]) -> list[CappedSyncRunClaim]:
        matched: list[CappedSyncRunClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_sync_run_claims(
    store: CappedSyncRunClaimStore,
    query: CappedSyncRunClaimQuery,
) -> list[CappedSyncRunClaim]:
    return query.apply(store.list())


@dataclass
class CappedSyncRunClaimView:
    """How screens and exports show a capped sync run claim."""

    code_text: str
    label_text: str
    approved_text: str
    accuracy_text: str
    archived: str
    external_ref: str
    name: str
    amount: str
    expires_at: str
    model_id: str
    rate: str
    status_label: str


def to_capped_sync_run_claim_view(item: CappedSyncRunClaim) -> CappedSyncRunClaimView:
    return CappedSyncRunClaimView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        approved_text=f"{item.approved}",
        accuracy_text=format(item.accuracy, ".2f"),
        archived=f"{item.archived}",
        external_ref=item.external_ref,
        name=item.name,
        amount=format(item.amount, ".2f"),
        expires_at=str(item.expires_at),
        model_id=truncate(item.model_id, 80),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_sync_run_claim_views(items: list[CappedSyncRunClaim]) -> list[CappedSyncRunClaimView]:
    views: list[CappedSyncRunClaimView] = []
    for item in items:
        views.append(to_capped_sync_run_claim_view(item))
    return views


def sum_capped_sync_run_claim_view(view: CappedSyncRunClaimView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_amount = float(view.amount)
    parsed_expires_at = int(view.expires_at)
    return parsed_accuracy + parsed_amount + float(parsed_expires_at)


def merge_capped_sync_run_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_sync_run_claim(score: float) -> str:
    """Names the band a capped sync run claim score falls in."""
    if score < 31.3:
        return "elevated"
    if score < 63.1:
        return "medium"
    return "high"


def capped_sync_run_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
