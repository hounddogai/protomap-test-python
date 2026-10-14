"""Seasonal steward rollups: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class SeasonalStewardRollupStatus(StrEnum):
    """Where a seasonal steward rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalStewardRollup:
    """One seasonal steward rollup, with what the planners need to act on it."""

    code: str
    name: str
    label: str
    budget: float
    description: str
    dataset_id: str
    active: bool
    category: str
    model_id: str
    owner_team: str
    status: SeasonalStewardRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStewardRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStewardRollupStatus) -> bool:
        match self.status:
            case SeasonalStewardRollupStatus.IDLE:
                return next_ == SeasonalStewardRollupStatus.DRAINING
            case SeasonalStewardRollupStatus.WARMING:
                return next_ == SeasonalStewardRollupStatus.READY or next_ == SeasonalStewardRollupStatus.STOPPED
            case SeasonalStewardRollupStatus.READY:
                match next_:
                    case SeasonalStewardRollupStatus.STOPPED:
                        return True
                return False
            case SeasonalStewardRollupStatus.DRAINING:
                return next_ == SeasonalStewardRollupStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalStewardRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal steward rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> SeasonalStewardRollup:
        return SeasonalStewardRollup(
            code=self.code,
            name=self.name,
            label=self.label,
            budget=self.budget,
            description=self.description,
            dataset_id=self.dataset_id,
            active=self.active,
            category=self.category,
            model_id=self.model_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_steward_rollup(code: str, name: str) -> SeasonalStewardRollup:
    """Starts a seasonal steward rollup in status idle."""
    return SeasonalStewardRollup(
        code=code,
        name=name,
        label="",
        budget=0.0,
        description="",
        dataset_id="",
        active=False,
        category="",
        model_id="",
        owner_team="",
        status=SeasonalStewardRollupStatus.IDLE,
    )


class SeasonalStewardRollupStore(Protocol):
    """Keeps seasonal steward rollups by code."""

    def find(self, code: str) -> SeasonalStewardRollup | None: ...

    def save(self, item: SeasonalStewardRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStewardRollup]: ...


@dataclass
class MemorySeasonalStewardRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStewardRollup]
    order: list[str]

    def find(self, code: str) -> SeasonalStewardRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStewardRollup) -> None:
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

    def list(self) -> list[SeasonalStewardRollup]:
        out: list[SeasonalStewardRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_steward_rollup_store() -> SeasonalStewardRollupStore:
    return MemorySeasonalStewardRollupStore(items={}, order=[])


@dataclass
class CachedSeasonalStewardRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStewardRollupStore
    entries: dict[str, SeasonalStewardRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStewardRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStewardRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStewardRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStewardRollup]:
        return self.inner.list()


def new_cached_seasonal_steward_rollup_store(
    inner: MemorySeasonalStewardRollupStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStewardRollupStore:
    return CachedSeasonalStewardRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStewardRollupQuery:
    """Selects seasonal steward rollups. Empty fields match all."""

    category: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStewardRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStewardRollup]) -> list[SeasonalStewardRollup]:
        matched: list[SeasonalStewardRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_steward_rollups(
    store: SeasonalStewardRollupStore,
    query: SeasonalStewardRollupQuery,
) -> list[SeasonalStewardRollup]:
    return query.apply(store.list())


def normalize_seasonal_steward_rollup_code(code: str) -> str:
    """Puts a seasonal steward rollup code in its canonical SSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSR-"):
        return clean
    return f"SSR-{clean.replace(' ', '-')}"


def seasonal_steward_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4955.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4955.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_steward_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_steward_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
