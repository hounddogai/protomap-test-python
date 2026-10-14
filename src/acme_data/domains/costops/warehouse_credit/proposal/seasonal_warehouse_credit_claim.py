"""Seasonal warehouse credit claims: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SeasonalWarehouseCreditClaimStatus(StrEnum):
    """Where a seasonal warehouse credit claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalWarehouseCreditClaim:
    """One seasonal warehouse credit claim, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    expires_at: int
    ceiling: float
    unit: str
    null_ratio: float
    timezone: str
    status: SeasonalWarehouseCreditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalWarehouseCreditClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalWarehouseCreditClaimStatus) -> bool:
        match self.status:
            case SeasonalWarehouseCreditClaimStatus.OPEN:
                return next_ == SeasonalWarehouseCreditClaimStatus.RESOLVED or next_ == SeasonalWarehouseCreditClaimStatus.ARCHIVED
            case SeasonalWarehouseCreditClaimStatus.IN_REVIEW:
                return next_ == SeasonalWarehouseCreditClaimStatus.REOPENED or next_ == SeasonalWarehouseCreditClaimStatus.ARCHIVED
            case SeasonalWarehouseCreditClaimStatus.RESOLVED:
                match next_:
                    case SeasonalWarehouseCreditClaimStatus.REOPENED:
                        return True
                return False
            case SeasonalWarehouseCreditClaimStatus.REOPENED:
                return next_ == SeasonalWarehouseCreditClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalWarehouseCreditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal warehouse credit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.null_ratio * float(self.expires_at), 2)

    def copy(self) -> SeasonalWarehouseCreditClaim:
        return SeasonalWarehouseCreditClaim(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            unit=self.unit,
            null_ratio=self.null_ratio,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_warehouse_credit_claim(code: str, label: str) -> SeasonalWarehouseCreditClaim:
    """Starts a seasonal warehouse credit claim in status open."""
    return SeasonalWarehouseCreditClaim(
        code=code,
        label=label,
        owner_id="",
        expires_at=0,
        ceiling=0.0,
        unit="",
        null_ratio=0.0,
        timezone="",
        status=SeasonalWarehouseCreditClaimStatus.OPEN,
    )


class SeasonalWarehouseCreditClaimStore(Protocol):
    """Keeps seasonal warehouse credit claims by code."""

    def find(self, code: str) -> SeasonalWarehouseCreditClaim | None: ...

    def save(self, item: SeasonalWarehouseCreditClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalWarehouseCreditClaim]: ...


@dataclass
class MemorySeasonalWarehouseCreditClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalWarehouseCreditClaim]
    order: list[str]

    def find(self, code: str) -> SeasonalWarehouseCreditClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalWarehouseCreditClaim) -> None:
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

    def list(self) -> list[SeasonalWarehouseCreditClaim]:
        out: list[SeasonalWarehouseCreditClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_warehouse_credit_claim_store() -> SeasonalWarehouseCreditClaimStore:
    return MemorySeasonalWarehouseCreditClaimStore(items={}, order=[])


@dataclass
class CachedSeasonalWarehouseCreditClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalWarehouseCreditClaimStore
    entries: dict[str, SeasonalWarehouseCreditClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalWarehouseCreditClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalWarehouseCreditClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalWarehouseCreditClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalWarehouseCreditClaim]:
        return self.inner.list()


def new_cached_seasonal_warehouse_credit_claim_store(
    inner: MemorySeasonalWarehouseCreditClaimStore,
    ttl: int,
    clock: Clock,
) -> SeasonalWarehouseCreditClaimStore:
    return CachedSeasonalWarehouseCreditClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalWarehouseCreditClaimQuery:
    """Selects seasonal warehouse credit claims. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalWarehouseCreditClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalWarehouseCreditClaim]) -> list[SeasonalWarehouseCreditClaim]:
        matched: list[SeasonalWarehouseCreditClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_warehouse_credit_claims(
    store: SeasonalWarehouseCreditClaimStore,
    query: SeasonalWarehouseCreditClaimQuery,
) -> list[SeasonalWarehouseCreditClaim]:
    return query.apply(store.list())


@dataclass
class SeasonalWarehouseCreditClaimView:
    """How screens and exports show a seasonal warehouse credit claim."""

    code: str
    label_text: str
    owner_id: str
    expires_at_text: str
    ceiling: str
    unit_text: str
    null_ratio: str
    timezone_text: str
    status_label: str


def to_seasonal_warehouse_credit_claim_view(item: SeasonalWarehouseCreditClaim) -> SeasonalWarehouseCreditClaimView:
    return SeasonalWarehouseCreditClaimView(
        code=item.code,
        label_text=item.label,
        owner_id=item.owner_id,
        expires_at_text=str(item.expires_at),
        ceiling=format(item.ceiling, ".2f"),
        unit_text=truncate(item.unit, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_warehouse_credit_claim_views(
    items: list[SeasonalWarehouseCreditClaim],
) -> list[SeasonalWarehouseCreditClaimView]:
    views: list[SeasonalWarehouseCreditClaimView] = []
    for item in items:
        views.append(to_seasonal_warehouse_credit_claim_view(item))
    return views


def sum_seasonal_warehouse_credit_claim_view(view: SeasonalWarehouseCreditClaimView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_ceiling = float(view.ceiling)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_expires_at) + parsed_ceiling + parsed_null_ratio


def seasonal_warehouse_credit_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95446.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95446.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_warehouse_credit_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_warehouse_credit_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_seasonal_warehouse_credit_claim(score: float) -> str:
    """Names the band a seasonal warehouse credit claim score falls in."""
    if score < 13.1:
        return "minimal"
    if score < 47.4:
        return "low"
    if score < 81.9:
        return "ok"
    return "watch"
