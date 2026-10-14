"""Batched sync run checkpoints: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.group.pending_cursor_batch import (
    PendingCursorBatch,
    pending_cursor_batch_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BatchedSyncRunCheckpointStatus(StrEnum):
    """Where a batched sync run checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedSyncRunCheckpoint:
    """A batched sync run checkpoint as the sync run team keeps it."""

    code: str
    label: str
    version: int
    ceiling: float
    region: str
    cost: float
    currency: str
    status: BatchedSyncRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSyncRunCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedSyncRunCheckpointStatus) -> bool:
        match self.status:
            case BatchedSyncRunCheckpointStatus.PLANNED:
                match next_:
                    case BatchedSyncRunCheckpointStatus.SCHEDULED | BatchedSyncRunCheckpointStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedSyncRunCheckpointStatus.SCHEDULED:
                return next_ == BatchedSyncRunCheckpointStatus.IN_PROGRESS or next_ == BatchedSyncRunCheckpointStatus.COMPLETED
            case BatchedSyncRunCheckpointStatus.IN_PROGRESS:
                match next_:
                    case BatchedSyncRunCheckpointStatus.CANCELLED:
                        return True
                return False
            case BatchedSyncRunCheckpointStatus.COMPLETED:
                return next_ == BatchedSyncRunCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedSyncRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched sync run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.cost + self.ceiling, 2)

    def copy(self) -> BatchedSyncRunCheckpoint:
        return BatchedSyncRunCheckpoint(
            code=self.code,
            label=self.label,
            version=self.version,
            ceiling=self.ceiling,
            region=self.region,
            cost=self.cost,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_sync_run_checkpoint(code: str, label: str) -> BatchedSyncRunCheckpoint:
    """Starts a batched sync run checkpoint in status planned."""
    return BatchedSyncRunCheckpoint(
        code=code,
        label=label,
        version=0,
        ceiling=0.0,
        region="",
        cost=0.0,
        currency="",
        status=BatchedSyncRunCheckpointStatus.PLANNED,
    )


class BatchedSyncRunCheckpointRule(Protocol):
    """A rule a batched sync run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]: ...


@dataclass
class BatchedSyncRunCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedSyncRunCheckpointCurrencyLengthRule:
    max_length: int

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSyncRunCheckpointCeilingRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class BatchedSyncRunCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class BatchedSyncRunCheckpointCostRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSyncRunCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSyncRunCheckpointValidator:
    """Runs every rule of a batched sync run checkpoint."""

    rules: list[BatchedSyncRunCheckpointRule]

    def validate(self, item: BatchedSyncRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedSyncRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSyncRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_sync_run_checkpoint_validator() -> BatchedSyncRunCheckpointValidator:
    return BatchedSyncRunCheckpointValidator(
        rules=[BatchedSyncRunCheckpointCodePrefixRule(prefix="Q"), BatchedSyncRunCheckpointCurrencyLengthRule(max_length=3600), BatchedSyncRunCheckpointCeilingRangeRule(min=7.9, max=4338.5), BatchedSyncRunCheckpointVersionRangeRule(min=16, max=3600), BatchedSyncRunCheckpointCostRangeRule(min=2.0, max=2192.1), BatchedSyncRunCheckpointLabelLengthRule(max_length=3600)],
    )


class BatchedSyncRunCheckpointStore(Protocol):
    """Keeps batched sync run checkpoints by code."""

    def find(self, code: str) -> BatchedSyncRunCheckpoint | None: ...

    def save(self, item: BatchedSyncRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSyncRunCheckpoint]: ...


@dataclass
class MemoryBatchedSyncRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSyncRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> BatchedSyncRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSyncRunCheckpoint) -> None:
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

    def list(self) -> list[BatchedSyncRunCheckpoint]:
        out: list[BatchedSyncRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_sync_run_checkpoint_store() -> BatchedSyncRunCheckpointStore:
    return MemoryBatchedSyncRunCheckpointStore(items={}, order=[])


@dataclass
class CachedBatchedSyncRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSyncRunCheckpointStore
    entries: dict[str, BatchedSyncRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSyncRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSyncRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSyncRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSyncRunCheckpoint]:
        return self.inner.list()


def new_cached_batched_sync_run_checkpoint_store(
    inner: MemoryBatchedSyncRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> BatchedSyncRunCheckpointStore:
    return CachedBatchedSyncRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSyncRunCheckpointQuery:
    """Selects batched sync run checkpoints. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSyncRunCheckpoint) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSyncRunCheckpoint]) -> list[BatchedSyncRunCheckpoint]:
        matched: list[BatchedSyncRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_sync_run_checkpoints(
    store: BatchedSyncRunCheckpointStore,
    query: BatchedSyncRunCheckpointQuery,
) -> list[BatchedSyncRunCheckpoint]:
    return query.apply(store.list())


@dataclass
class BatchedSyncRunCheckpointView:
    """How screens and exports show a batched sync run checkpoint."""

    code: str
    label_text: str
    version: str
    ceiling: str
    region: str
    cost: str
    currency: str
    status_label: str


def to_batched_sync_run_checkpoint_view(item: BatchedSyncRunCheckpoint) -> BatchedSyncRunCheckpointView:
    return BatchedSyncRunCheckpointView(
        code=item.code,
        label_text=item.label,
        version=str(item.version),
        ceiling=format(item.ceiling, ".2f"),
        region=item.region,
        cost=format(item.cost, ".2f"),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_batched_sync_run_checkpoint_views(
    items: list[BatchedSyncRunCheckpoint],
) -> list[BatchedSyncRunCheckpointView]:
    views: list[BatchedSyncRunCheckpointView] = []
    for item in items:
        views.append(to_batched_sync_run_checkpoint_view(item))
    return views


def sum_batched_sync_run_checkpoint_view(view: BatchedSyncRunCheckpointView) -> float:
    parsed_version = int(view.version)
    parsed_ceiling = float(view.ceiling)
    parsed_cost = float(view.cost)
    return float(parsed_version) + parsed_ceiling + parsed_cost


@dataclass
class BatchedSyncRunCheckpointWorkflow:
    """Moves batched sync run checkpoints through their life cycle and keeps a journal of what it did."""

    store: BatchedSyncRunCheckpointStore
    validator: BatchedSyncRunCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched sync run checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedSyncRunCheckpointStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched sync run checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedSyncRunCheckpointStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_batched_sync_run_checkpoint_workflow(
    store: BatchedSyncRunCheckpointStore,
    clock: Clock,
) -> BatchedSyncRunCheckpointWorkflow:
    return BatchedSyncRunCheckpointWorkflow(
        store=store,
        validator=default_batched_sync_run_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def batched_sync_run_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_batched_sync_run_checkpoint_code(code: str) -> str:
    """Puts a batched sync run checkpoint code in its canonical BSRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSRC-"):
        return clean
    return f"BSRC-{clean.replace(' ', '-')}"


def summarize_pending_cursor_batches_for_checkpoint(items: list[PendingCursorBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_sync_run_checkpoints_from_batch(
    items: list[PendingCursorBatch],
) -> list[BatchedSyncRunCheckpoint]:
    out: list[BatchedSyncRunCheckpoint] = []
    for item in items:
        derived = new_batched_sync_run_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_batched_sync_run_checkpoint(item: BatchedSyncRunCheckpoint) -> str:
    return pending_cursor_batch_bucket(item.projected_volume())
