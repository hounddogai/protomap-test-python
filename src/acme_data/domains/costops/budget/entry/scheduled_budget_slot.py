"""Scheduled budget slots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledBudgetSlotStatus(StrEnum):
    """Where a scheduled budget slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledBudgetSlot:
    """The record of a scheduled budget slot and its current status."""

    code: str
    name: str
    amount: float
    feature_name: str
    created_at: int
    updated_at: int
    summary: str
    batch_size: int
    accuracy: float
    checksum: str
    status: ScheduledBudgetSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBudgetSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBudgetSlotStatus) -> bool:
        match self.status:
            case ScheduledBudgetSlotStatus.DRAFT:
                return next_ == ScheduledBudgetSlotStatus.PENDING
            case ScheduledBudgetSlotStatus.PENDING:
                match next_:
                    case ScheduledBudgetSlotStatus.SUSPENDED:
                        return True
                return False
            case ScheduledBudgetSlotStatus.ACTIVE:
                return next_ == ScheduledBudgetSlotStatus.SUSPENDED
            case ScheduledBudgetSlotStatus.SUSPENDED:
                return next_ == ScheduledBudgetSlotStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledBudgetSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled budget slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled budget slot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) + float(self.created_at), 2)

    def copy(self) -> ScheduledBudgetSlot:
        return ScheduledBudgetSlot(
            code=self.code,
            name=self.name,
            amount=self.amount,
            feature_name=self.feature_name,
            created_at=self.created_at,
            updated_at=self.updated_at,
            summary=self.summary,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_budget_slot(code: str, name: str) -> ScheduledBudgetSlot:
    """Starts a scheduled budget slot in status draft."""
    return ScheduledBudgetSlot(
        code=code,
        name=name,
        amount=0.0,
        feature_name="",
        created_at=0,
        updated_at=0,
        summary="",
        batch_size=0,
        accuracy=0.0,
        checksum="",
        status=ScheduledBudgetSlotStatus.DRAFT,
    )


class ScheduledBudgetSlotRule(Protocol):
    """A rule a scheduled budget slot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBudgetSlot) -> list[str]: ...


@dataclass
class ScheduledBudgetSlotCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBudgetSlot) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBudgetSlotCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledBudgetSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledBudgetSlotBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBudgetSlot) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBudgetSlotSummaryLengthRule:
    max_length: int

    def check(self, item: ScheduledBudgetSlot) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBudgetSlotAmountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledBudgetSlot) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBudgetSlotValidator:
    """Runs every rule of a scheduled budget slot."""

    rules: list[ScheduledBudgetSlotRule]

    def validate(self, item: ScheduledBudgetSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledBudgetSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBudgetSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_budget_slot_validator() -> ScheduledBudgetSlotValidator:
    return ScheduledBudgetSlotValidator(
        rules=[ScheduledBudgetSlotCreatedAtRangeRule(min=255, max=1000), ScheduledBudgetSlotCodePrefixRule(prefix="OPS"), ScheduledBudgetSlotBatchSizeRangeRule(min=32, max=3600), ScheduledBudgetSlotSummaryLengthRule(max_length=120), ScheduledBudgetSlotAmountRangeRule(min=4.2, max=4668.6)],
    )


class ScheduledBudgetSlotStore(Protocol):
    """Keeps scheduled budget slots by code."""

    def find(self, code: str) -> ScheduledBudgetSlot | None: ...

    def save(self, item: ScheduledBudgetSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBudgetSlot]: ...


@dataclass
class MemoryScheduledBudgetSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBudgetSlot]
    order: list[str]

    def find(self, code: str) -> ScheduledBudgetSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBudgetSlot) -> None:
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

    def list(self) -> list[ScheduledBudgetSlot]:
        out: list[ScheduledBudgetSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_budget_slot_store() -> ScheduledBudgetSlotStore:
    return MemoryScheduledBudgetSlotStore(items={}, order=[])


@dataclass
class CachedScheduledBudgetSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBudgetSlotStore
    entries: dict[str, ScheduledBudgetSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBudgetSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBudgetSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBudgetSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBudgetSlot]:
        return self.inner.list()


def new_cached_scheduled_budget_slot_store(
    inner: MemoryScheduledBudgetSlotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBudgetSlotStore:
    return CachedScheduledBudgetSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBudgetSlotQuery:
    """Selects scheduled budget slots. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBudgetSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBudgetSlot]) -> list[ScheduledBudgetSlot]:
        matched: list[ScheduledBudgetSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_budget_slots(
    store: ScheduledBudgetSlotStore,
    query: ScheduledBudgetSlotQuery,
) -> list[ScheduledBudgetSlot]:
    return query.apply(store.list())


@dataclass
class ScheduledBudgetSlotService:
    """Moves scheduled budget slots through their life cycle and keeps a journal of what it did."""

    store: ScheduledBudgetSlotStore
    validator: ScheduledBudgetSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledBudgetSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledBudgetSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_budget_slot_service(store: ScheduledBudgetSlotStore, clock: Clock) -> ScheduledBudgetSlotService:
    return ScheduledBudgetSlotService(
        store=store,
        validator=default_scheduled_budget_slot_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_budget_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_budget_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_budget_slot_code(code: str) -> str:
    """Puts a scheduled budget slot code in its canonical SBS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBS-"):
        return clean
    return f"SBS-{clean.replace(' ', '-')}"


def scheduled_budget_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
