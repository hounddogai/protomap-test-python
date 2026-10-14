"""Regional budget digests: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_variance.idle_cluster_agreement import IdleClusterAgreement
from acme_data.domains.costops.idle_cluster.cluster_variance.seasonal_idle_cluster_variance import (
    classify_seasonal_idle_cluster_variance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalBudgetDigestStatus(StrEnum):
    """Where a regional budget digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalBudgetDigest:
    """A regional budget digest as the budget team keeps it."""

    code: str
    name: str
    priority: int
    budget: float
    floor_value: float
    approved: bool
    locale: str
    description: str
    attributes: dict[str, str]
    revision: int
    status: RegionalBudgetDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBudgetDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalBudgetDigestStatus) -> bool:
        match self.status:
            case RegionalBudgetDigestStatus.IDLE:
                return next_ == RegionalBudgetDigestStatus.DRAINING or next_ == RegionalBudgetDigestStatus.STOPPED
            case RegionalBudgetDigestStatus.WARMING:
                match next_:
                    case RegionalBudgetDigestStatus.READY:
                        return True
                return False
            case RegionalBudgetDigestStatus.READY:
                match next_:
                    case RegionalBudgetDigestStatus.STOPPED:
                        return True
                return False
            case RegionalBudgetDigestStatus.DRAINING:
                return next_ == RegionalBudgetDigestStatus.STOPPED
        return False

    def move_to(self, next_: RegionalBudgetDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional budget digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.floor_value - self.budget, 2)

    def copy(self) -> RegionalBudgetDigest:
        return RegionalBudgetDigest(
            code=self.code,
            name=self.name,
            priority=self.priority,
            budget=self.budget,
            floor_value=self.floor_value,
            approved=self.approved,
            locale=self.locale,
            description=self.description,
            attributes=self.attributes,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_budget_digest(code: str, name: str) -> RegionalBudgetDigest:
    """Starts a regional budget digest in status idle."""
    return RegionalBudgetDigest(
        code=code,
        name=name,
        priority=0,
        budget=0.0,
        floor_value=0.0,
        approved=False,
        locale="",
        description="",
        attributes={},
        revision=0,
        status=RegionalBudgetDigestStatus.IDLE,
    )


class RegionalBudgetDigestStore(Protocol):
    """Keeps regional budget digests by code."""

    def find(self, code: str) -> RegionalBudgetDigest | None: ...

    def save(self, item: RegionalBudgetDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBudgetDigest]: ...


@dataclass
class MemoryRegionalBudgetDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBudgetDigest]
    order: list[str]

    def find(self, code: str) -> RegionalBudgetDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBudgetDigest) -> None:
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

    def list(self) -> list[RegionalBudgetDigest]:
        out: list[RegionalBudgetDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_budget_digest_store() -> RegionalBudgetDigestStore:
    return MemoryRegionalBudgetDigestStore(items={}, order=[])


@dataclass
class CachedRegionalBudgetDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBudgetDigestStore
    entries: dict[str, RegionalBudgetDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBudgetDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBudgetDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBudgetDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBudgetDigest]:
        return self.inner.list()


def new_cached_regional_budget_digest_store(
    inner: MemoryRegionalBudgetDigestStore,
    ttl: int,
    clock: Clock,
) -> RegionalBudgetDigestStore:
    return CachedRegionalBudgetDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBudgetDigestQuery:
    """Selects regional budget digests. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBudgetDigest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBudgetDigest]) -> list[RegionalBudgetDigest]:
        matched: list[RegionalBudgetDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_budget_digests(
    store: RegionalBudgetDigestStore,
    query: RegionalBudgetDigestQuery,
) -> list[RegionalBudgetDigest]:
    return query.apply(store.list())


def regional_budget_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_budget_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8731.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8731.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_budget_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-budget-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_agreements_for_digest(items: list[IdleClusterAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_regional_budget_digests_from_agreement(items: list[IdleClusterAgreement]) -> list[RegionalBudgetDigest]:
    out: list[RegionalBudgetDigest] = []
    for item in items:
        derived = new_regional_budget_digest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_regional_budget_digest(item: RegionalBudgetDigest) -> str:
    return classify_seasonal_idle_cluster_variance(item.effective_load())
