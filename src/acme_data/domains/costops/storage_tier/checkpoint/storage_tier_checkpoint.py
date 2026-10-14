"""Storage tier checkpoints: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.cycle.primary_warehouse_credit_notice import (
    primary_warehouse_credit_notice_weight,
)
from acme_data.domains.costops.warehouse_credit.cycle.warehouse_credit_ledger import WarehouseCreditLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StorageTierCheckpointStatus(StrEnum):
    """Where a storage tier checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierCheckpoint:
    """A storage tier checkpoint as the storage tier team keeps it."""

    code: str
    name: str
    visible: bool
    expires_at: int
    grace_days: int
    dataset_id: str
    status: StorageTierCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierCheckpointStatus) -> bool:
        match self.status:
            case StorageTierCheckpointStatus.NEW:
                match next_:
                    case StorageTierCheckpointStatus.FAILED:
                        return True
                return False
            case StorageTierCheckpointStatus.QUEUED:
                return next_ == StorageTierCheckpointStatus.RUNNING or next_ == StorageTierCheckpointStatus.DONE
            case StorageTierCheckpointStatus.RUNNING:
                return next_ == StorageTierCheckpointStatus.DONE
            case StorageTierCheckpointStatus.DONE:
                return next_ == StorageTierCheckpointStatus.FAILED
        return False

    def move_to(self, next_: StorageTierCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.expires_at) + float(self.grace_days), 2)

    def copy(self) -> StorageTierCheckpoint:
        return StorageTierCheckpoint(
            code=self.code,
            name=self.name,
            visible=self.visible,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_checkpoint(code: str, name: str) -> StorageTierCheckpoint:
    """Starts a storage tier checkpoint in status new."""
    return StorageTierCheckpoint(
        code=code,
        name=name,
        visible=False,
        expires_at=0,
        grace_days=0,
        dataset_id="",
        status=StorageTierCheckpointStatus.NEW,
    )


class StorageTierCheckpointRule(Protocol):
    """A rule a storage tier checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierCheckpoint) -> list[str]: ...


@dataclass
class StorageTierCheckpointGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierCheckpoint) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierCheckpointAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: StorageTierCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is unknown"]
        return []


@dataclass
class StorageTierCheckpointRequiredNameRule:
    message: str

    def check(self, item: StorageTierCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierCheckpointValidator:
    """Runs every rule of a storage tier checkpoint."""

    rules: list[StorageTierCheckpointRule]

    def validate(self, item: StorageTierCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_checkpoint_validator() -> StorageTierCheckpointValidator:
    return StorageTierCheckpointValidator(
        rules=[StorageTierCheckpointGraceDaysRangeRule(min=32, max=64), StorageTierCheckpointCodePrefixRule(prefix="Q"), StorageTierCheckpointAllowedDatasetIdRule(allowed=["manual", "primary"]), StorageTierCheckpointRequiredNameRule(message="storage tier checkpoint needs this field")],
    )


class StorageTierCheckpointStore(Protocol):
    """Keeps storage tier checkpoints by code."""

    def find(self, code: str) -> StorageTierCheckpoint | None: ...

    def save(self, item: StorageTierCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierCheckpoint]: ...


@dataclass
class MemoryStorageTierCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierCheckpoint]
    order: list[str]

    def find(self, code: str) -> StorageTierCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierCheckpoint) -> None:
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

    def list(self) -> list[StorageTierCheckpoint]:
        out: list[StorageTierCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_checkpoint_store() -> StorageTierCheckpointStore:
    return MemoryStorageTierCheckpointStore(items={}, order=[])


@dataclass
class CachedStorageTierCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierCheckpointStore
    entries: dict[str, StorageTierCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierCheckpoint]:
        return self.inner.list()


def new_cached_storage_tier_checkpoint_store(
    inner: MemoryStorageTierCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StorageTierCheckpointStore:
    return CachedStorageTierCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierCheckpointQuery:
    """Selects storage tier checkpoints. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierCheckpoint]) -> list[StorageTierCheckpoint]:
        matched: list[StorageTierCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_checkpoints(
    store: StorageTierCheckpointStore,
    query: StorageTierCheckpointQuery,
) -> list[StorageTierCheckpoint]:
    return query.apply(store.list())


@dataclass
class StorageTierCheckpointView:
    """How screens and exports show a storage tier checkpoint."""

    code_text: str
    name_text: str
    visible_text: str
    expires_at_text: str
    grace_days: str
    dataset_id: str
    status_label: str


def to_storage_tier_checkpoint_view(item: StorageTierCheckpoint) -> StorageTierCheckpointView:
    return StorageTierCheckpointView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        visible_text=f"{item.visible}",
        expires_at_text=str(item.expires_at),
        grace_days=str(item.grace_days),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_checkpoint_views(items: list[StorageTierCheckpoint]) -> list[StorageTierCheckpointView]:
    views: list[StorageTierCheckpointView] = []
    for item in items:
        views.append(to_storage_tier_checkpoint_view(item))
    return views


def sum_storage_tier_checkpoint_view(view: StorageTierCheckpointView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_expires_at) + float(parsed_grace_days)


@dataclass
class StorageTierCheckpointManager:
    """Moves storage tier checkpoints through their life cycle and keeps a journal of what it did."""

    store: StorageTierCheckpointStore
    validator: StorageTierCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_storage_tier_checkpoint_manager(
    store: StorageTierCheckpointStore,
    clock: Clock,
) -> StorageTierCheckpointManager:
    return StorageTierCheckpointManager(
        store=store,
        validator=default_storage_tier_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def storage_tier_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def storage_tier_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def storage_tier_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4275.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4275.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_warehouse_credit_ledgers_for_checkpoint(items: list[WarehouseCreditLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_storage_tier_checkpoints_from_ledger(items: list[WarehouseCreditLedger]) -> list[StorageTierCheckpoint]:
    out: list[StorageTierCheckpoint] = []
    for item in items:
        derived = new_storage_tier_checkpoint(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_storage_tier_checkpoint(item: StorageTierCheckpoint) -> float:
    return primary_warehouse_credit_notice_weight(8, True)
