"""Tiered storage tier checkpoints: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TieredStorageTierCheckpointStatus(StrEnum):
    """Where a tiered storage tier checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredStorageTierCheckpoint:
    """One tiered storage tier checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    partition: str
    limit: int
    dataset_id: str
    bytes_scanned: int
    timezone: str
    score: float
    margin: float
    notes: str
    status: TieredStorageTierCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStorageTierCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredStorageTierCheckpointStatus) -> bool:
        match self.status:
            case TieredStorageTierCheckpointStatus.DRAFT:
                return next_ == TieredStorageTierCheckpointStatus.CLOSED
            case TieredStorageTierCheckpointStatus.PENDING:
                return next_ == TieredStorageTierCheckpointStatus.CLOSED
            case TieredStorageTierCheckpointStatus.ACTIVE:
                return next_ == TieredStorageTierCheckpointStatus.SUSPENDED or next_ == TieredStorageTierCheckpointStatus.CLOSED
            case TieredStorageTierCheckpointStatus.SUSPENDED:
                return next_ == TieredStorageTierCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: TieredStorageTierCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered storage tier checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) * float(self.limit), 2)

    def copy(self) -> TieredStorageTierCheckpoint:
        return TieredStorageTierCheckpoint(
            code=self.code,
            label=self.label,
            partition=self.partition,
            limit=self.limit,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            score=self.score,
            margin=self.margin,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_storage_tier_checkpoint(code: str, label: str) -> TieredStorageTierCheckpoint:
    """Starts a tiered storage tier checkpoint in status draft."""
    return TieredStorageTierCheckpoint(
        code=code,
        label=label,
        partition="",
        limit=0,
        dataset_id="",
        bytes_scanned=0,
        timezone="",
        score=0.0,
        margin=0.0,
        notes="",
        status=TieredStorageTierCheckpointStatus.DRAFT,
    )


class TieredStorageTierCheckpointRule(Protocol):
    """A rule a tiered storage tier checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]: ...


@dataclass
class TieredStorageTierCheckpointLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TieredStorageTierCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStorageTierCheckpointAllowedNotesRule:
    allowed: list[str]

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is above maximum"]
        return []


@dataclass
class TieredStorageTierCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredStorageTierCheckpointRequiredCodeRule:
    message: str

    def check(self, item: TieredStorageTierCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredStorageTierCheckpointValidator:
    """Runs every rule of a tiered storage tier checkpoint."""

    rules: list[TieredStorageTierCheckpointRule]

    def validate(self, item: TieredStorageTierCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredStorageTierCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredStorageTierCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_storage_tier_checkpoint_validator() -> TieredStorageTierCheckpointValidator:
    return TieredStorageTierCheckpointValidator(
        rules=[TieredStorageTierCheckpointLimitRangeRule(min=32, max=255), TieredStorageTierCheckpointLabelLengthRule(max_length=120), TieredStorageTierCheckpointAllowedNotesRule(allowed=[]), TieredStorageTierCheckpointPartitionLengthRule(max_length=64), TieredStorageTierCheckpointRequiredCodeRule(message="tiered storage tier checkpoint needs a value")],
    )


class TieredStorageTierCheckpointStore(Protocol):
    """Keeps tiered storage tier checkpoints by code."""

    def find(self, code: str) -> TieredStorageTierCheckpoint | None: ...

    def save(self, item: TieredStorageTierCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStorageTierCheckpoint]: ...


@dataclass
class MemoryTieredStorageTierCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStorageTierCheckpoint]
    order: list[str]

    def find(self, code: str) -> TieredStorageTierCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStorageTierCheckpoint) -> None:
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

    def list(self) -> list[TieredStorageTierCheckpoint]:
        out: list[TieredStorageTierCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_storage_tier_checkpoint_store() -> TieredStorageTierCheckpointStore:
    return MemoryTieredStorageTierCheckpointStore(items={}, order=[])


@dataclass
class CachedTieredStorageTierCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStorageTierCheckpointStore
    entries: dict[str, TieredStorageTierCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStorageTierCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStorageTierCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStorageTierCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStorageTierCheckpoint]:
        return self.inner.list()


def new_cached_tiered_storage_tier_checkpoint_store(
    inner: MemoryTieredStorageTierCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TieredStorageTierCheckpointStore:
    return CachedTieredStorageTierCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredStorageTierCheckpointQuery:
    """Selects tiered storage tier checkpoints. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStorageTierCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStorageTierCheckpoint]) -> list[TieredStorageTierCheckpoint]:
        matched: list[TieredStorageTierCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_storage_tier_checkpoints(
    store: TieredStorageTierCheckpointStore,
    query: TieredStorageTierCheckpointQuery,
) -> list[TieredStorageTierCheckpoint]:
    return query.apply(store.list())


@dataclass
class TieredStorageTierCheckpointDesk:
    """Moves tiered storage tier checkpoints through their life cycle and keeps a journal of what it did."""

    store: TieredStorageTierCheckpointStore
    validator: TieredStorageTierCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered storage tier checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredStorageTierCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered storage tier checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredStorageTierCheckpointStatus.CLOSED)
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


def new_tiered_storage_tier_checkpoint_desk(
    store: TieredStorageTierCheckpointStore,
    clock: Clock,
) -> TieredStorageTierCheckpointDesk:
    return TieredStorageTierCheckpointDesk(
        store=store,
        validator=default_tiered_storage_tier_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def tiered_storage_tier_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_tiered_storage_tier_checkpoint(score: float) -> str:
    """Names the band a tiered storage tier checkpoint score falls in."""
    if score < 36.8:
        return "watch"
    if score < 43.7:
        return "medium"
    if score < 48.8:
        return "high"
    if score < 90.0:
        return "low"
    return "critical"


def tiered_storage_tier_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_storage_tier_checkpoint_code(code: str) -> str:
    """Puts a tiered storage tier checkpoint code in its canonical TSTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSTC-"):
        return clean
    return f"TSTC-{clean.replace(' ', '-')}"
