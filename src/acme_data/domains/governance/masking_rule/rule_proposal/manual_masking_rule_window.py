"""Manual masking rule windows: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ManualMaskingRuleWindowStatus(StrEnum):
    """Where a manual masking rule window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualMaskingRuleWindow:
    """One manual masking rule window, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    ceiling: float
    version: int
    limit: int
    accuracy: float
    phone: str
    expires_at: int
    weight: float
    notes: str
    status: ManualMaskingRuleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRuleWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRuleWindowStatus) -> bool:
        match self.status:
            case ManualMaskingRuleWindowStatus.DRAFT:
                return next_ == ManualMaskingRuleWindowStatus.ACTIVE
            case ManualMaskingRuleWindowStatus.PENDING:
                match next_:
                    case ManualMaskingRuleWindowStatus.SUSPENDED | ManualMaskingRuleWindowStatus.CLOSED:
                        return True
                return False
            case ManualMaskingRuleWindowStatus.ACTIVE:
                match next_:
                    case ManualMaskingRuleWindowStatus.CLOSED:
                        return True
                return False
            case ManualMaskingRuleWindowStatus.SUSPENDED:
                match next_:
                    case ManualMaskingRuleWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMaskingRuleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(self.accuracy - float(self.limit), 2)

    def copy(self) -> ManualMaskingRuleWindow:
        return ManualMaskingRuleWindow(
            code=self.code,
            name=self.name,
            budget=self.budget,
            ceiling=self.ceiling,
            version=self.version,
            limit=self.limit,
            accuracy=self.accuracy,
            phone=self.phone,
            expires_at=self.expires_at,
            weight=self.weight,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_masking_rule_window(code: str, name: str) -> ManualMaskingRuleWindow:
    """Starts a manual masking rule window in status draft."""
    return ManualMaskingRuleWindow(
        code=code,
        name=name,
        budget=0.0,
        ceiling=0.0,
        version=0,
        limit=0,
        accuracy=0.0,
        phone="",
        expires_at=0,
        weight=0.0,
        notes="",
        status=ManualMaskingRuleWindowStatus.DRAFT,
    )


class ManualMaskingRuleWindowStore(Protocol):
    """Keeps manual masking rule windows by code."""

    def find(self, code: str) -> ManualMaskingRuleWindow | None: ...

    def save(self, item: ManualMaskingRuleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMaskingRuleWindow]: ...


@dataclass
class MemoryManualMaskingRuleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMaskingRuleWindow]
    order: list[str]

    def find(self, code: str) -> ManualMaskingRuleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMaskingRuleWindow) -> None:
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

    def list(self) -> list[ManualMaskingRuleWindow]:
        out: list[ManualMaskingRuleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_masking_rule_window_store() -> ManualMaskingRuleWindowStore:
    return MemoryManualMaskingRuleWindowStore(items={}, order=[])


@dataclass
class CachedManualMaskingRuleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMaskingRuleWindowStore
    entries: dict[str, ManualMaskingRuleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMaskingRuleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMaskingRuleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMaskingRuleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMaskingRuleWindow]:
        return self.inner.list()


def new_cached_manual_masking_rule_window_store(
    inner: MemoryManualMaskingRuleWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualMaskingRuleWindowStore:
    return CachedManualMaskingRuleWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMaskingRuleWindowQuery:
    """Selects manual masking rule windows. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMaskingRuleWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMaskingRuleWindow]) -> list[ManualMaskingRuleWindow]:
        matched: list[ManualMaskingRuleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_masking_rule_windows(
    store: ManualMaskingRuleWindowStore,
    query: ManualMaskingRuleWindowQuery,
) -> list[ManualMaskingRuleWindow]:
    return query.apply(store.list())


def manual_masking_rule_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28911.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28911.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_masking_rule_window(score: float) -> str:
    """Names the band a manual masking rule window score falls in."""
    if score < 55.9:
        return "high"
    if score < 78.0:
        return "ok"
    if score < 92.6:
        return "medium"
    return "watch"


def normalize_manual_masking_rule_window_code(code: str) -> str:
    """Puts a manual masking rule window code in its canonical MMRW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMRW-"):
        return clean
    return f"MMRW-{clean.replace(' ', '-')}"
