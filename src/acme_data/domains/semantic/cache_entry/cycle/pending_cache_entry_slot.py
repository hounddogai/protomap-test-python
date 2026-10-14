"""Pending cache entry slots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class PendingCacheEntrySlotStatus(StrEnum):
    """Where a pending cache entry slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCacheEntrySlot:
    """A pending cache entry slot as the cache entry team keeps it."""

    code: str
    name: str
    created_at: int
    floor_value: float
    unit: str
    duration_minutes: int
    grace_days: int
    status: PendingCacheEntrySlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntrySlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntrySlotStatus) -> bool:
        match self.status:
            case PendingCacheEntrySlotStatus.PROPOSED:
                return next_ == PendingCacheEntrySlotStatus.WITHDRAWN
            case PendingCacheEntrySlotStatus.APPROVED:
                match next_:
                    case PendingCacheEntrySlotStatus.REJECTED | PendingCacheEntrySlotStatus.WITHDRAWN:
                        return True
                return False
            case PendingCacheEntrySlotStatus.REJECTED:
                match next_:
                    case PendingCacheEntrySlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCacheEntrySlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'pending cache entry slot'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.created_at) * float(self.duration_minutes), 2)

    def copy(self) -> PendingCacheEntrySlot:
        return PendingCacheEntrySlot(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            floor_value=self.floor_value,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_cache_entry_slot(code: str, name: str) -> PendingCacheEntrySlot:
    """Starts a pending cache entry slot in status proposed."""
    return PendingCacheEntrySlot(
        code=code,
        name=name,
        created_at=0,
        floor_value=0.0,
        unit="",
        duration_minutes=0,
        grace_days=0,
        status=PendingCacheEntrySlotStatus.PROPOSED,
    )


class PendingCacheEntrySlotRule(Protocol):
    """A rule a pending cache entry slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingCacheEntrySlot) -> list[str]: ...


@dataclass
class PendingCacheEntrySlotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PendingCacheEntrySlotRequiredUnitRule:
    message: str

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntrySlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCacheEntrySlotCodeLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntrySlotUnitLengthRule:
    max_length: int

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCacheEntrySlotRequiredNameRule:
    message: str

    def check(self, item: PendingCacheEntrySlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCacheEntrySlotValidator:
    """Runs every rule of a pending cache entry slot."""

    rules: list[PendingCacheEntrySlotRule]

    def validate(self, item: PendingCacheEntrySlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingCacheEntrySlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCacheEntrySlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cache_entry_slot_validator() -> PendingCacheEntrySlotValidator:
    return PendingCacheEntrySlotValidator(
        rules=[PendingCacheEntrySlotGraceDaysRangeRule(min=16, max=255), PendingCacheEntrySlotRequiredUnitRule(message="pending cache entry slot needs an entry"), PendingCacheEntrySlotDurationMinutesRangeRule(min=64, max=64), PendingCacheEntrySlotCodeLengthRule(max_length=255), PendingCacheEntrySlotUnitLengthRule(max_length=32), PendingCacheEntrySlotRequiredNameRule(message="pending cache entry slot needs an entry")],
    )


class PendingCacheEntrySlotStore(Protocol):
    """Keeps pending cache entry slots by code."""

    def find(self, code: str) -> PendingCacheEntrySlot | None: ...

    def save(self, item: PendingCacheEntrySlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntrySlot]: ...


@dataclass
class MemoryPendingCacheEntrySlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntrySlot]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntrySlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntrySlot) -> None:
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

    def list(self) -> list[PendingCacheEntrySlot]:
        out: list[PendingCacheEntrySlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_slot_store() -> PendingCacheEntrySlotStore:
    return MemoryPendingCacheEntrySlotStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntrySlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntrySlotStore
    entries: dict[str, PendingCacheEntrySlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntrySlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntrySlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntrySlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntrySlot]:
        return self.inner.list()


def new_cached_pending_cache_entry_slot_store(
    inner: MemoryPendingCacheEntrySlotStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntrySlotStore:
    return CachedPendingCacheEntrySlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntrySlotQuery:
    """Selects pending cache entry slots. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntrySlot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntrySlot]) -> list[PendingCacheEntrySlot]:
        matched: list[PendingCacheEntrySlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_slots(
    store: PendingCacheEntrySlotStore,
    query: PendingCacheEntrySlotQuery,
) -> list[PendingCacheEntrySlot]:
    return query.apply(store.list())


@dataclass
class PendingCacheEntrySlotWorkflow:
    """Moves pending cache entry slots through their life cycle and keeps a journal of what it did."""

    store: PendingCacheEntrySlotStore
    validator: PendingCacheEntrySlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCacheEntrySlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cache entry slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCacheEntrySlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_cache_entry_slot_workflow(
    store: PendingCacheEntrySlotStore,
    clock: Clock,
) -> PendingCacheEntrySlotWorkflow:
    return PendingCacheEntrySlotWorkflow(
        store=store,
        validator=default_pending_cache_entry_slot_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_cache_entry_slot(score: float) -> str:
    """Names the band a pending cache entry slot score falls in."""
    if score < 59.9:
        return "medium"
    if score < 70.9:
        return "ok"
    if score < 79.0:
        return "watch"
    return "high"


def normalize_pending_cache_entry_slot_code(code: str) -> str:
    """Puts a pending cache entry slot code in its canonical PCES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCES-"):
        return clean
    return f"PCES-{clean.replace(' ', '-')}"
