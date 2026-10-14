"""Batched join path rollups: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BatchedJoinPathRollupStatus(StrEnum):
    """Where a batched join path rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedJoinPathRollup:
    """One batched join path rollup, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    maximum: float
    reviewer: str
    label: str
    active: bool
    archived: bool
    status: BatchedJoinPathRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedJoinPathRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedJoinPathRollupStatus) -> bool:
        match self.status:
            case BatchedJoinPathRollupStatus.IDLE:
                match next_:
                    case BatchedJoinPathRollupStatus.WARMING | BatchedJoinPathRollupStatus.READY:
                        return True
                return False
            case BatchedJoinPathRollupStatus.WARMING:
                match next_:
                    case BatchedJoinPathRollupStatus.STOPPED:
                        return True
                return False
            case BatchedJoinPathRollupStatus.READY:
                match next_:
                    case BatchedJoinPathRollupStatus.STOPPED:
                        return True
                return False
            case BatchedJoinPathRollupStatus.DRAINING:
                match next_:
                    case BatchedJoinPathRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedJoinPathRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched join path rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> BatchedJoinPathRollup:
        return BatchedJoinPathRollup(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            maximum=self.maximum,
            reviewer=self.reviewer,
            label=self.label,
            active=self.active,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_join_path_rollup(code: str, name: str) -> BatchedJoinPathRollup:
    """Starts a batched join path rollup in status idle."""
    return BatchedJoinPathRollup(
        code=code,
        name=name,
        sample_rate=0.0,
        maximum=0.0,
        reviewer="",
        label="",
        active=False,
        archived=False,
        status=BatchedJoinPathRollupStatus.IDLE,
    )


class BatchedJoinPathRollupRule(Protocol):
    """A rule a batched join path rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedJoinPathRollup) -> list[str]: ...


@dataclass
class BatchedJoinPathRollupLabelLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathRollupCodeLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathRollupRequiredCodeRule:
    message: str

    def check(self, item: BatchedJoinPathRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathRollupReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedJoinPathRollup) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedJoinPathRollupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedJoinPathRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class BatchedJoinPathRollupValidator:
    """Runs every rule of a batched join path rollup."""

    rules: list[BatchedJoinPathRollupRule]

    def validate(self, item: BatchedJoinPathRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedJoinPathRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedJoinPathRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_join_path_rollup_validator() -> BatchedJoinPathRollupValidator:
    return BatchedJoinPathRollupValidator(
        rules=[BatchedJoinPathRollupLabelLengthRule(max_length=64), BatchedJoinPathRollupCodeLengthRule(max_length=120), BatchedJoinPathRollupRequiredCodeRule(message="batched join path rollup needs a value"), BatchedJoinPathRollupReviewerLengthRule(max_length=3600), BatchedJoinPathRollupAllowedLabelRule(allowed=["pending", "scheduled", "capped"])],
    )


class BatchedJoinPathRollupStore(Protocol):
    """Keeps batched join path rollups by code."""

    def find(self, code: str) -> BatchedJoinPathRollup | None: ...

    def save(self, item: BatchedJoinPathRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedJoinPathRollup]: ...


@dataclass
class MemoryBatchedJoinPathRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedJoinPathRollup]
    order: list[str]

    def find(self, code: str) -> BatchedJoinPathRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedJoinPathRollup) -> None:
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

    def list(self) -> list[BatchedJoinPathRollup]:
        out: list[BatchedJoinPathRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_join_path_rollup_store() -> BatchedJoinPathRollupStore:
    return MemoryBatchedJoinPathRollupStore(items={}, order=[])


@dataclass
class CachedBatchedJoinPathRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedJoinPathRollupStore
    entries: dict[str, BatchedJoinPathRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedJoinPathRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedJoinPathRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedJoinPathRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedJoinPathRollup]:
        return self.inner.list()


def new_cached_batched_join_path_rollup_store(
    inner: MemoryBatchedJoinPathRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedJoinPathRollupStore:
    return CachedBatchedJoinPathRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedJoinPathRollupQuery:
    """Selects batched join path rollups. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedJoinPathRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedJoinPathRollup]) -> list[BatchedJoinPathRollup]:
        matched: list[BatchedJoinPathRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_join_path_rollups(
    store: BatchedJoinPathRollupStore,
    query: BatchedJoinPathRollupQuery,
) -> list[BatchedJoinPathRollup]:
    return query.apply(store.list())


@dataclass
class BatchedJoinPathRollupManager:
    """Moves batched join path rollups through their life cycle and keeps a journal of what it did."""

    store: BatchedJoinPathRollupStore
    validator: BatchedJoinPathRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched join path rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedJoinPathRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched join path rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedJoinPathRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_batched_join_path_rollup_manager(
    store: BatchedJoinPathRollupStore,
    clock: Clock,
) -> BatchedJoinPathRollupManager:
    return BatchedJoinPathRollupManager(
        store=store,
        validator=default_batched_join_path_rollup_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_join_path_rollup_code(code: str) -> str:
    """Puts a batched join path rollup code in its canonical BJPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BJPR-"):
        return clean
    return f"BJPR-{clean.replace(' ', '-')}"


def classify_batched_join_path_rollup(score: float) -> str:
    """Names the band a batched join path rollup score falls in."""
    if score < 24.9:
        return "ok"
    if score < 33.3:
        return "watch"
    if score < 62.1:
        return "high"
    return "medium"
