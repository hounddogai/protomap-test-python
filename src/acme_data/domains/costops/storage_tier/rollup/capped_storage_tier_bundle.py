"""Capped storage tier bundles: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedStorageTierBundleStatus(StrEnum):
    """Where a capped storage tier bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedStorageTierBundle:
    """The record of a capped storage tier bundle and its current status."""

    code: str
    title: str
    pinned: bool
    currency: str
    window_days: int
    name: str
    score: float
    drift: float
    limit: int
    status: CappedStorageTierBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStorageTierBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedStorageTierBundleStatus) -> bool:
        match self.status:
            case CappedStorageTierBundleStatus.PROPOSED:
                match next_:
                    case CappedStorageTierBundleStatus.REJECTED:
                        return True
                return False
            case CappedStorageTierBundleStatus.APPROVED:
                return next_ == CappedStorageTierBundleStatus.WITHDRAWN
            case CappedStorageTierBundleStatus.REJECTED:
                return next_ == CappedStorageTierBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedStorageTierBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped storage tier bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.window_days) - self.drift, 2)

    def copy(self) -> CappedStorageTierBundle:
        return CappedStorageTierBundle(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            currency=self.currency,
            window_days=self.window_days,
            name=self.name,
            score=self.score,
            drift=self.drift,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_storage_tier_bundle(code: str, title: str) -> CappedStorageTierBundle:
    """Starts a capped storage tier bundle in status proposed."""
    return CappedStorageTierBundle(
        code=code,
        title=title,
        pinned=False,
        currency="",
        window_days=0,
        name="",
        score=0.0,
        drift=0.0,
        limit=0,
        status=CappedStorageTierBundleStatus.PROPOSED,
    )


class CappedStorageTierBundleStore(Protocol):
    """Keeps capped storage tier bundles by code."""

    def find(self, code: str) -> CappedStorageTierBundle | None: ...

    def save(self, item: CappedStorageTierBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStorageTierBundle]: ...


@dataclass
class MemoryCappedStorageTierBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStorageTierBundle]
    order: list[str]

    def find(self, code: str) -> CappedStorageTierBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStorageTierBundle) -> None:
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

    def list(self) -> list[CappedStorageTierBundle]:
        out: list[CappedStorageTierBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_storage_tier_bundle_store() -> CappedStorageTierBundleStore:
    return MemoryCappedStorageTierBundleStore(items={}, order=[])


@dataclass
class CachedCappedStorageTierBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStorageTierBundleStore
    entries: dict[str, CappedStorageTierBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStorageTierBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStorageTierBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStorageTierBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStorageTierBundle]:
        return self.inner.list()


def new_cached_capped_storage_tier_bundle_store(
    inner: MemoryCappedStorageTierBundleStore,
    ttl: int,
    clock: Clock,
) -> CappedStorageTierBundleStore:
    return CachedCappedStorageTierBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStorageTierBundleQuery:
    """Selects capped storage tier bundles. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStorageTierBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStorageTierBundle]) -> list[CappedStorageTierBundle]:
        matched: list[CappedStorageTierBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_storage_tier_bundles(
    store: CappedStorageTierBundleStore,
    query: CappedStorageTierBundleQuery,
) -> list[CappedStorageTierBundle]:
    return query.apply(store.list())


@dataclass
class CappedStorageTierBundleView:
    """How screens and exports show a capped storage tier bundle."""

    code: str
    title: str
    pinned_text: str
    currency: str
    window_days: str
    name_text: str
    score: str
    drift: str
    limit: str
    status_label: str


def to_capped_storage_tier_bundle_view(item: CappedStorageTierBundle) -> CappedStorageTierBundleView:
    return CappedStorageTierBundleView(
        code=item.code,
        title=item.title,
        pinned_text=f"{item.pinned}",
        currency=item.currency,
        window_days=str(item.window_days),
        name_text=item.name,
        score=format(item.score, ".2f"),
        drift=format(item.drift, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_capped_storage_tier_bundle_views(items: list[CappedStorageTierBundle]) -> list[CappedStorageTierBundleView]:
    views: list[CappedStorageTierBundleView] = []
    for item in items:
        views.append(to_capped_storage_tier_bundle_view(item))
    return views


def sum_capped_storage_tier_bundle_view(view: CappedStorageTierBundleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_score = float(view.score)
    parsed_drift = float(view.drift)
    return float(parsed_window_days) + parsed_score + parsed_drift


def capped_storage_tier_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9684.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9684.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_storage_tier_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_capped_storage_tier_bundle(score: float) -> str:
    """Names the band a capped storage tier bundle score falls in."""
    if score < 46.9:
        return "high"
    if score < 67.4:
        return "watch"
    return "medium"


def capped_storage_tier_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
