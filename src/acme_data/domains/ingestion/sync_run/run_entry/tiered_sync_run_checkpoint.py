"""Tiered sync run checkpoints: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredSyncRunCheckpointStatus(StrEnum):
    """Where a tiered sync run checkpoint is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredSyncRunCheckpoint:
    """A tiered sync run checkpoint as the sync run team keeps it."""

    code: str
    name: str
    rate: float
    limit: int
    score: float
    status: TieredSyncRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSyncRunCheckpointStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSyncRunCheckpointStatus) -> bool:
        match self.status:
            case TieredSyncRunCheckpointStatus.REQUESTED:
                match next_:
                    case TieredSyncRunCheckpointStatus.REVOKED:
                        return True
                return False
            case TieredSyncRunCheckpointStatus.GRANTED:
                match next_:
                    case TieredSyncRunCheckpointStatus.REVOKED:
                        return True
                return False
            case TieredSyncRunCheckpointStatus.REVOKED:
                return next_ == TieredSyncRunCheckpointStatus.EXPIRED
        return False

    def move_to(self, next_: TieredSyncRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered sync run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered sync run checkpoint'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.limit) * self.score, 2)

    def copy(self) -> TieredSyncRunCheckpoint:
        return TieredSyncRunCheckpoint(
            code=self.code,
            name=self.name,
            rate=self.rate,
            limit=self.limit,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_sync_run_checkpoint(code: str, name: str) -> TieredSyncRunCheckpoint:
    """Starts a tiered sync run checkpoint in status requested."""
    return TieredSyncRunCheckpoint(
        code=code,
        name=name,
        rate=0.0,
        limit=0,
        score=0.0,
        status=TieredSyncRunCheckpointStatus.REQUESTED,
    )


class TieredSyncRunCheckpointRule(Protocol):
    """A rule a tiered sync run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]: ...


@dataclass
class TieredSyncRunCheckpointNameLengthRule:
    max_length: int

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSyncRunCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSyncRunCheckpointAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class TieredSyncRunCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSyncRunCheckpointLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSyncRunCheckpointRequiredNameRule:
    message: str

    def check(self, item: TieredSyncRunCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSyncRunCheckpointValidator:
    """Runs every rule of a tiered sync run checkpoint."""

    rules: list[TieredSyncRunCheckpointRule]

    def validate(self, item: TieredSyncRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredSyncRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSyncRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_sync_run_checkpoint_validator() -> TieredSyncRunCheckpointValidator:
    return TieredSyncRunCheckpointValidator(
        rules=[TieredSyncRunCheckpointNameLengthRule(max_length=32), TieredSyncRunCheckpointCodePrefixRule(prefix="REF"), TieredSyncRunCheckpointAllowedCodeRule(allowed=[]), TieredSyncRunCheckpointCodeLengthRule(max_length=16), TieredSyncRunCheckpointLimitRangeRule(min=86400, max=86400), TieredSyncRunCheckpointRequiredNameRule(message="tiered sync run checkpoint needs a value")],
    )


class TieredSyncRunCheckpointStore(Protocol):
    """Keeps tiered sync run checkpoints by code."""

    def find(self, code: str) -> TieredSyncRunCheckpoint | None: ...

    def save(self, item: TieredSyncRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSyncRunCheckpoint]: ...


@dataclass
class MemoryTieredSyncRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSyncRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> TieredSyncRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSyncRunCheckpoint) -> None:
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

    def list(self) -> list[TieredSyncRunCheckpoint]:
        out: list[TieredSyncRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_sync_run_checkpoint_store() -> TieredSyncRunCheckpointStore:
    return MemoryTieredSyncRunCheckpointStore(items={}, order=[])


@dataclass
class CachedTieredSyncRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSyncRunCheckpointStore
    entries: dict[str, TieredSyncRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSyncRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSyncRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSyncRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSyncRunCheckpoint]:
        return self.inner.list()


def new_cached_tiered_sync_run_checkpoint_store(
    inner: MemoryTieredSyncRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TieredSyncRunCheckpointStore:
    return CachedTieredSyncRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredSyncRunCheckpointQuery:
    """Selects tiered sync run checkpoints. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSyncRunCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSyncRunCheckpoint]) -> list[TieredSyncRunCheckpoint]:
        matched: list[TieredSyncRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_sync_run_checkpoints(
    store: TieredSyncRunCheckpointStore,
    query: TieredSyncRunCheckpointQuery,
) -> list[TieredSyncRunCheckpoint]:
    return query.apply(store.list())


@dataclass
class TieredSyncRunCheckpointDesk:
    """Moves tiered sync run checkpoints through their life cycle and keeps a journal of what it did."""

    store: TieredSyncRunCheckpointStore
    validator: TieredSyncRunCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered sync run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSyncRunCheckpointStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered sync run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSyncRunCheckpointStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_tiered_sync_run_checkpoint_desk(
    store: TieredSyncRunCheckpointStore,
    clock: Clock,
) -> TieredSyncRunCheckpointDesk:
    return TieredSyncRunCheckpointDesk(
        store=store,
        validator=default_tiered_sync_run_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_sync_run_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_sync_run_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_sync_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
