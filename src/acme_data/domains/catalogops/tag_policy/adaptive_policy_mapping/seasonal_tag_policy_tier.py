"""Seasonal tag policy tiers: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.reservation.domain_reservation import domain_reservation_weight
from acme_data.domains.catalogops.domain.reservation.domain_template import DomainTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SeasonalTagPolicyTierStatus(StrEnum):
    """Where a seasonal tag policy tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalTagPolicyTier:
    """A seasonal tag policy tier as the tag policy team keeps it."""

    code: str
    title: str
    accuracy: float
    job_id: str
    bytes_scanned: int
    score: float
    dataset_id: str
    window_days: int
    capacity: int
    watermark: int
    status: SeasonalTagPolicyTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalTagPolicyTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalTagPolicyTierStatus) -> bool:
        match self.status:
            case SeasonalTagPolicyTierStatus.REQUESTED:
                return next_ == SeasonalTagPolicyTierStatus.REVOKED or next_ == SeasonalTagPolicyTierStatus.EXPIRED
            case SeasonalTagPolicyTierStatus.GRANTED:
                match next_:
                    case SeasonalTagPolicyTierStatus.REVOKED | SeasonalTagPolicyTierStatus.EXPIRED:
                        return True
                return False
            case SeasonalTagPolicyTierStatus.REVOKED:
                return next_ == SeasonalTagPolicyTierStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalTagPolicyTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal tag policy tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal tag policy tier'} {self.code}"

    def effective_load(self) -> float:
        return round(self.accuracy - float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalTagPolicyTier:
        return SeasonalTagPolicyTier(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            score=self.score,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            capacity=self.capacity,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_tag_policy_tier(code: str, title: str) -> SeasonalTagPolicyTier:
    """Starts a seasonal tag policy tier in status requested."""
    return SeasonalTagPolicyTier(
        code=code,
        title=title,
        accuracy=0.0,
        job_id="",
        bytes_scanned=0,
        score=0.0,
        dataset_id="",
        window_days=0,
        capacity=0,
        watermark=0,
        status=SeasonalTagPolicyTierStatus.REQUESTED,
    )


class SeasonalTagPolicyTierStore(Protocol):
    """Keeps seasonal tag policy tiers by code."""

    def find(self, code: str) -> SeasonalTagPolicyTier | None: ...

    def save(self, item: SeasonalTagPolicyTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalTagPolicyTier]: ...


@dataclass
class MemorySeasonalTagPolicyTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalTagPolicyTier]
    order: list[str]

    def find(self, code: str) -> SeasonalTagPolicyTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalTagPolicyTier) -> None:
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

    def list(self) -> list[SeasonalTagPolicyTier]:
        out: list[SeasonalTagPolicyTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_tag_policy_tier_store() -> SeasonalTagPolicyTierStore:
    return MemorySeasonalTagPolicyTierStore(items={}, order=[])


@dataclass
class CachedSeasonalTagPolicyTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalTagPolicyTierStore
    entries: dict[str, SeasonalTagPolicyTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalTagPolicyTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalTagPolicyTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalTagPolicyTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalTagPolicyTier]:
        return self.inner.list()


def new_cached_seasonal_tag_policy_tier_store(
    inner: MemorySeasonalTagPolicyTierStore,
    ttl: int,
    clock: Clock,
) -> SeasonalTagPolicyTierStore:
    return CachedSeasonalTagPolicyTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalTagPolicyTierQuery:
    """Selects seasonal tag policy tiers. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalTagPolicyTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalTagPolicyTier]) -> list[SeasonalTagPolicyTier]:
        matched: list[SeasonalTagPolicyTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_tag_policy_tiers(
    store: SeasonalTagPolicyTierStore,
    query: SeasonalTagPolicyTierQuery,
) -> list[SeasonalTagPolicyTier]:
    return query.apply(store.list())


def seasonal_tag_policy_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def seasonal_tag_policy_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22375.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22375.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_tag_policy_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_domain_templates_for_tier(items: list[DomainTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_seasonal_tag_policy_tiers_from_template(items: list[DomainTemplate]) -> list[SeasonalTagPolicyTier]:
    out: list[SeasonalTagPolicyTier] = []
    for item in items:
        derived = new_seasonal_tag_policy_tier(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_seasonal_tag_policy_tier(item: SeasonalTagPolicyTier) -> float:
    return domain_reservation_weight(9, True)
