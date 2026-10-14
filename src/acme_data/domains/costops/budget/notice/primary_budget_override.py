"""Primary budget overrides: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryBudgetOverrideStatus(StrEnum):
    """Where a primary budget override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryBudgetOverride:
    """A primary budget override. Its code is unique within a tenant."""

    code: str
    label: str
    summary: str
    score: float
    source: str
    status: PrimaryBudgetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBudgetOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryBudgetOverrideStatus) -> bool:
        match self.status:
            case PrimaryBudgetOverrideStatus.PROPOSED:
                return next_ == PrimaryBudgetOverrideStatus.APPROVED or next_ == PrimaryBudgetOverrideStatus.WITHDRAWN
            case PrimaryBudgetOverrideStatus.APPROVED:
                return next_ == PrimaryBudgetOverrideStatus.REJECTED
            case PrimaryBudgetOverrideStatus.REJECTED:
                return next_ == PrimaryBudgetOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryBudgetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary budget override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryBudgetOverride:
        return PrimaryBudgetOverride(
            code=self.code,
            label=self.label,
            summary=self.summary,
            score=self.score,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_budget_override(code: str, label: str) -> PrimaryBudgetOverride:
    """Starts a primary budget override in status proposed."""
    return PrimaryBudgetOverride(
        code=code,
        label=label,
        summary="",
        score=0.0,
        source="",
        status=PrimaryBudgetOverrideStatus.PROPOSED,
    )


class PrimaryBudgetOverrideStore(Protocol):
    """Keeps primary budget overrides by code."""

    def find(self, code: str) -> PrimaryBudgetOverride | None: ...

    def save(self, item: PrimaryBudgetOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBudgetOverride]: ...


@dataclass
class MemoryPrimaryBudgetOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBudgetOverride]
    order: list[str]

    def find(self, code: str) -> PrimaryBudgetOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBudgetOverride) -> None:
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

    def list(self) -> list[PrimaryBudgetOverride]:
        out: list[PrimaryBudgetOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_budget_override_store() -> PrimaryBudgetOverrideStore:
    return MemoryPrimaryBudgetOverrideStore(items={}, order=[])


@dataclass
class CachedPrimaryBudgetOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBudgetOverrideStore
    entries: dict[str, PrimaryBudgetOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBudgetOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBudgetOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBudgetOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBudgetOverride]:
        return self.inner.list()


def new_cached_primary_budget_override_store(
    inner: MemoryPrimaryBudgetOverrideStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBudgetOverrideStore:
    return CachedPrimaryBudgetOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBudgetOverrideQuery:
    """Selects primary budget overrides. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBudgetOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBudgetOverride]) -> list[PrimaryBudgetOverride]:
        matched: list[PrimaryBudgetOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_budget_overrides(
    store: PrimaryBudgetOverrideStore,
    query: PrimaryBudgetOverrideQuery,
) -> list[PrimaryBudgetOverride]:
    return query.apply(store.list())


def probe_primary_budget_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-budget-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_budget_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89378.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89378.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_budget_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_primary_budget_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
