"""Idle cluster slots: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterSlotStatus(StrEnum):
    """Where a idle cluster slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterSlot:
    """The record of a idle cluster slot and its current status."""

    code: str
    label: str
    owner_team: str
    external_ref: str
    threshold: float
    channel: str
    status: IdleClusterSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterSlotStatus) -> bool:
        match self.status:
            case IdleClusterSlotStatus.DRAFT:
                match next_:
                    case IdleClusterSlotStatus.ACTIVE:
                        return True
                return False
            case IdleClusterSlotStatus.PENDING:
                match next_:
                    case IdleClusterSlotStatus.ACTIVE:
                        return True
                return False
            case IdleClusterSlotStatus.ACTIVE:
                match next_:
                    case IdleClusterSlotStatus.SUSPENDED:
                        return True
                return False
            case IdleClusterSlotStatus.SUSPENDED:
                return next_ == IdleClusterSlotStatus.CLOSED
        return False

    def move_to(self, next_: IdleClusterSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'idle cluster slot'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> IdleClusterSlot:
        return IdleClusterSlot(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            threshold=self.threshold,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_slot(code: str, label: str) -> IdleClusterSlot:
    """Starts a idle cluster slot in status draft."""
    return IdleClusterSlot(
        code=code,
        label=label,
        owner_team="",
        external_ref="",
        threshold=0.0,
        channel="",
        status=IdleClusterSlotStatus.DRAFT,
    )


class IdleClusterSlotRule(Protocol):
    """A rule a idle cluster slot must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterSlot) -> list[str]: ...


@dataclass
class IdleClusterSlotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterSlot) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterSlotCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterSlotCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterSlotRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterSlotOwnerTeamLengthRule:
    max_length: int

    def check(self, item: IdleClusterSlot) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterSlotValidator:
    """Runs every rule of a idle cluster slot."""

    rules: list[IdleClusterSlotRule]

    def validate(self, item: IdleClusterSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_slot_validator() -> IdleClusterSlotValidator:
    return IdleClusterSlotValidator(
        rules=[IdleClusterSlotThresholdRangeRule(min=2.2, max=626.1), IdleClusterSlotCodeLengthRule(max_length=3600), IdleClusterSlotCodePrefixRule(prefix="X"), IdleClusterSlotRequiredCodeRule(message="idle cluster slot needs an entry"), IdleClusterSlotOwnerTeamLengthRule(max_length=1000)],
    )


class IdleClusterSlotStore(Protocol):
    """Keeps idle cluster slots by code."""

    def find(self, code: str) -> IdleClusterSlot | None: ...

    def save(self, item: IdleClusterSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterSlot]: ...


@dataclass
class MemoryIdleClusterSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterSlot]
    order: list[str]

    def find(self, code: str) -> IdleClusterSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterSlot) -> None:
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

    def list(self) -> list[IdleClusterSlot]:
        out: list[IdleClusterSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_slot_store() -> IdleClusterSlotStore:
    return MemoryIdleClusterSlotStore(items={}, order=[])


@dataclass
class CachedIdleClusterSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterSlotStore
    entries: dict[str, IdleClusterSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterSlot]:
        return self.inner.list()


def new_cached_idle_cluster_slot_store(
    inner: MemoryIdleClusterSlotStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterSlotStore:
    return CachedIdleClusterSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterSlotQuery:
    """Selects idle cluster slots. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterSlot]) -> list[IdleClusterSlot]:
        matched: list[IdleClusterSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_slots(store: IdleClusterSlotStore, query: IdleClusterSlotQuery) -> list[IdleClusterSlot]:
    return query.apply(store.list())


@dataclass
class IdleClusterSlotCoordinator:
    """Moves idle cluster slots through their life cycle and keeps a journal of what it did."""

    store: IdleClusterSlotStore
    validator: IdleClusterSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_idle_cluster_slot_coordinator(store: IdleClusterSlotStore, clock: Clock) -> IdleClusterSlotCoordinator:
    return IdleClusterSlotCoordinator(
        store=store,
        validator=default_idle_cluster_slot_validator(),
        clock=clock,
        journal=[],
    )


def probe_idle_cluster_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_idle_cluster_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
