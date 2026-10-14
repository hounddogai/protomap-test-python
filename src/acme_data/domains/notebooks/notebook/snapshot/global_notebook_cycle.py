"""Global notebook cycles: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalNotebookCycleStatus(StrEnum):
    """Where a global notebook cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalNotebookCycle:
    """One global notebook cycle, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    active: bool
    currency: str
    budget: float
    sample_rate: float
    attempts: int
    status: GlobalNotebookCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalNotebookCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalNotebookCycleStatus) -> bool:
        match self.status:
            case GlobalNotebookCycleStatus.CREATED:
                return next_ == GlobalNotebookCycleStatus.PUBLISHED
            case GlobalNotebookCycleStatus.VALIDATED:
                match next_:
                    case GlobalNotebookCycleStatus.PUBLISHED | GlobalNotebookCycleStatus.RETIRED:
                        return True
                return False
            case GlobalNotebookCycleStatus.PUBLISHED:
                match next_:
                    case GlobalNotebookCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalNotebookCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global notebook cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.attempts) + self.budget, 2)

    def copy(self) -> GlobalNotebookCycle:
        return GlobalNotebookCycle(
            code=self.code,
            title=self.title,
            score=self.score,
            active=self.active,
            currency=self.currency,
            budget=self.budget,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_notebook_cycle(code: str, title: str) -> GlobalNotebookCycle:
    """Starts a global notebook cycle in status created."""
    return GlobalNotebookCycle(
        code=code,
        title=title,
        score=0.0,
        active=False,
        currency="",
        budget=0.0,
        sample_rate=0.0,
        attempts=0,
        status=GlobalNotebookCycleStatus.CREATED,
    )


class GlobalNotebookCycleStore(Protocol):
    """Keeps global notebook cycles by code."""

    def find(self, code: str) -> GlobalNotebookCycle | None: ...

    def save(self, item: GlobalNotebookCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalNotebookCycle]: ...


@dataclass
class MemoryGlobalNotebookCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalNotebookCycle]
    order: list[str]

    def find(self, code: str) -> GlobalNotebookCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalNotebookCycle) -> None:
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

    def list(self) -> list[GlobalNotebookCycle]:
        out: list[GlobalNotebookCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_notebook_cycle_store() -> GlobalNotebookCycleStore:
    return MemoryGlobalNotebookCycleStore(items={}, order=[])


@dataclass
class CachedGlobalNotebookCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalNotebookCycleStore
    entries: dict[str, GlobalNotebookCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalNotebookCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalNotebookCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalNotebookCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalNotebookCycle]:
        return self.inner.list()


def new_cached_global_notebook_cycle_store(
    inner: MemoryGlobalNotebookCycleStore,
    ttl: int,
    clock: Clock,
) -> GlobalNotebookCycleStore:
    return CachedGlobalNotebookCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalNotebookCycleQuery:
    """Selects global notebook cycles. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalNotebookCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalNotebookCycle]) -> list[GlobalNotebookCycle]:
        matched: list[GlobalNotebookCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_notebook_cycles(
    store: GlobalNotebookCycleStore,
    query: GlobalNotebookCycleQuery,
) -> list[GlobalNotebookCycle]:
    return query.apply(store.list())


def probe_global_notebook_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-notebook-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_notebook_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77719.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77719.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_notebook_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
