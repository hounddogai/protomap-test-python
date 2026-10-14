"""Weighted domain overrides: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedDomainOverrideStatus(StrEnum):
    """Where a weighted domain override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedDomainOverride:
    """A weighted domain override as the domain team keeps it."""

    code: str
    title: str
    segment: str
    accuracy: float
    grace_days: int
    country: str
    status: WeightedDomainOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDomainOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedDomainOverrideStatus) -> bool:
        match self.status:
            case WeightedDomainOverrideStatus.OPEN:
                return next_ == WeightedDomainOverrideStatus.REOPENED or next_ == WeightedDomainOverrideStatus.ARCHIVED
            case WeightedDomainOverrideStatus.IN_REVIEW:
                return next_ == WeightedDomainOverrideStatus.RESOLVED or next_ == WeightedDomainOverrideStatus.ARCHIVED
            case WeightedDomainOverrideStatus.RESOLVED:
                match next_:
                    case WeightedDomainOverrideStatus.REOPENED | WeightedDomainOverrideStatus.ARCHIVED:
                        return True
                return False
            case WeightedDomainOverrideStatus.REOPENED:
                match next_:
                    case WeightedDomainOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDomainOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted domain override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(self.accuracy - float(self.grace_days), 2)

    def copy(self) -> WeightedDomainOverride:
        return WeightedDomainOverride(
            code=self.code,
            title=self.title,
            segment=self.segment,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_domain_override(code: str, title: str) -> WeightedDomainOverride:
    """Starts a weighted domain override in status open."""
    return WeightedDomainOverride(
        code=code,
        title=title,
        segment="",
        accuracy=0.0,
        grace_days=0,
        country="",
        status=WeightedDomainOverrideStatus.OPEN,
    )


class WeightedDomainOverrideStore(Protocol):
    """Keeps weighted domain overrides by code."""

    def find(self, code: str) -> WeightedDomainOverride | None: ...

    def save(self, item: WeightedDomainOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDomainOverride]: ...


@dataclass
class MemoryWeightedDomainOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDomainOverride]
    order: list[str]

    def find(self, code: str) -> WeightedDomainOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDomainOverride) -> None:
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

    def list(self) -> list[WeightedDomainOverride]:
        out: list[WeightedDomainOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_domain_override_store() -> WeightedDomainOverrideStore:
    return MemoryWeightedDomainOverrideStore(items={}, order=[])


@dataclass
class CachedWeightedDomainOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDomainOverrideStore
    entries: dict[str, WeightedDomainOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDomainOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDomainOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDomainOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDomainOverride]:
        return self.inner.list()


def new_cached_weighted_domain_override_store(
    inner: MemoryWeightedDomainOverrideStore,
    ttl: int,
    clock: Clock,
) -> WeightedDomainOverrideStore:
    return CachedWeightedDomainOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDomainOverrideQuery:
    """Selects weighted domain overrides. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDomainOverride) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDomainOverride]) -> list[WeightedDomainOverride]:
        matched: list[WeightedDomainOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_domain_overrides(
    store: WeightedDomainOverrideStore,
    query: WeightedDomainOverrideQuery,
) -> list[WeightedDomainOverride]:
    return query.apply(store.list())


def probe_weighted_domain_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-domain-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_domain_override_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_weighted_domain_override(score: float) -> str:
    """Names the band a weighted domain override score falls in."""
    if score < 53.8:
        return "low"
    if score < 70.1:
        return "high"
    if score < 84.1:
        return "watch"
    return "critical"
