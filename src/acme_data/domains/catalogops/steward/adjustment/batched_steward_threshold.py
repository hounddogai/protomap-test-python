"""Batched steward thresholds: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class BatchedStewardThresholdStatus(StrEnum):
    """Where a batched steward threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedStewardThreshold:
    """A batched steward threshold as the steward team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    updated_at: int
    row_count: int
    feature_name: str
    summary: str
    attempts: int
    weight: float
    version: int
    rate: float
    status: BatchedStewardThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedStewardThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedStewardThresholdStatus) -> bool:
        match self.status:
            case BatchedStewardThresholdStatus.IDLE:
                match next_:
                    case BatchedStewardThresholdStatus.READY | BatchedStewardThresholdStatus.STOPPED:
                        return True
                return False
            case BatchedStewardThresholdStatus.WARMING:
                return next_ == BatchedStewardThresholdStatus.READY or next_ == BatchedStewardThresholdStatus.STOPPED
            case BatchedStewardThresholdStatus.READY:
                return next_ == BatchedStewardThresholdStatus.DRAINING or next_ == BatchedStewardThresholdStatus.STOPPED
            case BatchedStewardThresholdStatus.DRAINING:
                match next_:
                    case BatchedStewardThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedStewardThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched steward threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(self.weight * float(self.attempts), 2)

    def copy(self) -> BatchedStewardThreshold:
        return BatchedStewardThreshold(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            updated_at=self.updated_at,
            row_count=self.row_count,
            feature_name=self.feature_name,
            summary=self.summary,
            attempts=self.attempts,
            weight=self.weight,
            version=self.version,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_steward_threshold(code: str, name: str) -> BatchedStewardThreshold:
    """Starts a batched steward threshold in status idle."""
    return BatchedStewardThreshold(
        code=code,
        name=name,
        attributes={},
        updated_at=0,
        row_count=0,
        feature_name="",
        summary="",
        attempts=0,
        weight=0.0,
        version=0,
        rate=0.0,
        status=BatchedStewardThresholdStatus.IDLE,
    )


class BatchedStewardThresholdRule(Protocol):
    """A rule a batched steward threshold must pass. Check returns its problems, or none."""

    def check(self, item: BatchedStewardThreshold) -> list[str]: ...


@dataclass
class BatchedStewardThresholdRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedStewardThreshold) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedStewardThresholdWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedStewardThreshold) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedStewardThresholdAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: BatchedStewardThreshold) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedStewardThresholdValidator:
    """Runs every rule of a batched steward threshold."""

    rules: list[BatchedStewardThresholdRule]

    def validate(self, item: BatchedStewardThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedStewardThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedStewardThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_steward_threshold_validator() -> BatchedStewardThresholdValidator:
    return BatchedStewardThresholdValidator(
        rules=[BatchedStewardThresholdRowCountRangeRule(min=32, max=86400), BatchedStewardThresholdWeightRangeRule(min=4.8, max=636.6), BatchedStewardThresholdAttemptsRangeRule(min=32, max=86400)],
    )


class BatchedStewardThresholdStore(Protocol):
    """Keeps batched steward thresholds by code."""

    def find(self, code: str) -> BatchedStewardThreshold | None: ...

    def save(self, item: BatchedStewardThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedStewardThreshold]: ...


@dataclass
class MemoryBatchedStewardThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedStewardThreshold]
    order: list[str]

    def find(self, code: str) -> BatchedStewardThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedStewardThreshold) -> None:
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

    def list(self) -> list[BatchedStewardThreshold]:
        out: list[BatchedStewardThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_steward_threshold_store() -> BatchedStewardThresholdStore:
    return MemoryBatchedStewardThresholdStore(items={}, order=[])


@dataclass
class CachedBatchedStewardThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedStewardThresholdStore
    entries: dict[str, BatchedStewardThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedStewardThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedStewardThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedStewardThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedStewardThreshold]:
        return self.inner.list()


def new_cached_batched_steward_threshold_store(
    inner: MemoryBatchedStewardThresholdStore,
    ttl: int,
    clock: Clock,
) -> BatchedStewardThresholdStore:
    return CachedBatchedStewardThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedStewardThresholdQuery:
    """Selects batched steward thresholds. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedStewardThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedStewardThreshold]) -> list[BatchedStewardThreshold]:
        matched: list[BatchedStewardThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_steward_thresholds(
    store: BatchedStewardThresholdStore,
    query: BatchedStewardThresholdQuery,
) -> list[BatchedStewardThreshold]:
    return query.apply(store.list())


@dataclass
class BatchedStewardThresholdDesk:
    """Moves batched steward thresholds through their life cycle and keeps a journal of what it did."""

    store: BatchedStewardThresholdStore
    validator: BatchedStewardThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedStewardThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched steward threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedStewardThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_steward_threshold_desk(
    store: BatchedStewardThresholdStore,
    clock: Clock,
) -> BatchedStewardThresholdDesk:
    return BatchedStewardThresholdDesk(
        store=store,
        validator=default_batched_steward_threshold_validator(),
        clock=clock,
        journal=[],
    )


def batched_steward_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_steward_threshold_code(code: str) -> str:
    """Puts a batched steward threshold code in its canonical BST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BST-"):
        return clean
    return f"BST-{clean.replace(' ', '-')}"
