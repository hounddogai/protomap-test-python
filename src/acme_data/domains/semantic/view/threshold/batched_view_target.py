"""Batched view targets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedViewTargetStatus(StrEnum):
    """Where a batched view target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedViewTarget:
    """A batched view target as the view team keeps it."""

    code: str
    label: str
    job_id: str
    archived: bool
    ends_at: int
    window_days: int
    status: BatchedViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedViewTargetStatus) -> bool:
        match self.status:
            case BatchedViewTargetStatus.NEW:
                return next_ == BatchedViewTargetStatus.RUNNING or next_ == BatchedViewTargetStatus.FAILED
            case BatchedViewTargetStatus.QUEUED:
                match next_:
                    case BatchedViewTargetStatus.DONE:
                        return True
                return False
            case BatchedViewTargetStatus.RUNNING:
                return next_ == BatchedViewTargetStatus.FAILED
            case BatchedViewTargetStatus.DONE:
                return next_ == BatchedViewTargetStatus.FAILED
        return False

    def move_to(self, next_: BatchedViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched view target'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) + float(self.window_days), 2)

    def copy(self) -> BatchedViewTarget:
        return BatchedViewTarget(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            archived=self.archived,
            ends_at=self.ends_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_view_target(code: str, label: str) -> BatchedViewTarget:
    """Starts a batched view target in status new."""
    return BatchedViewTarget(
        code=code,
        label=label,
        job_id="",
        archived=False,
        ends_at=0,
        window_days=0,
        status=BatchedViewTargetStatus.NEW,
    )


class BatchedViewTargetRule(Protocol):
    """A rule a batched view target must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewTarget) -> list[str]: ...


@dataclass
class BatchedViewTargetCodeLengthRule:
    max_length: int

    def check(self, item: BatchedViewTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewTargetRequiredJobIdRule:
    message: str

    def check(self, item: BatchedViewTarget) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewTargetJobIdLengthRule:
    max_length: int

    def check(self, item: BatchedViewTarget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewTargetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedViewTarget) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedViewTargetRequiredLabelRule:
    message: str

    def check(self, item: BatchedViewTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewTargetValidator:
    """Runs every rule of a batched view target."""

    rules: list[BatchedViewTargetRule]

    def validate(self, item: BatchedViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_target_validator() -> BatchedViewTargetValidator:
    return BatchedViewTargetValidator(
        rules=[BatchedViewTargetCodeLengthRule(max_length=32), BatchedViewTargetRequiredJobIdRule(message="batched view target needs a value"), BatchedViewTargetJobIdLengthRule(max_length=64), BatchedViewTargetEndsAtRangeRule(min=64, max=255), BatchedViewTargetRequiredLabelRule(message="batched view target needs this field")],
    )


class BatchedViewTargetStore(Protocol):
    """Keeps batched view targets by code."""

    def find(self, code: str) -> BatchedViewTarget | None: ...

    def save(self, item: BatchedViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewTarget]: ...


@dataclass
class MemoryBatchedViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewTarget]
    order: list[str]

    def find(self, code: str) -> BatchedViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewTarget) -> None:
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

    def list(self) -> list[BatchedViewTarget]:
        out: list[BatchedViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_target_store() -> BatchedViewTargetStore:
    return MemoryBatchedViewTargetStore(items={}, order=[])


@dataclass
class CachedBatchedViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewTargetStore
    entries: dict[str, BatchedViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewTarget]:
        return self.inner.list()


def new_cached_batched_view_target_store(
    inner: MemoryBatchedViewTargetStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewTargetStore:
    return CachedBatchedViewTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedViewTargetQuery:
    """Selects batched view targets. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewTarget]) -> list[BatchedViewTarget]:
        matched: list[BatchedViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_targets(
    store: BatchedViewTargetStore,
    query: BatchedViewTargetQuery,
) -> list[BatchedViewTarget]:
    return query.apply(store.list())


@dataclass
class BatchedViewTargetDesk:
    """Moves batched view targets through their life cycle and keeps a journal of what it did."""

    store: BatchedViewTargetStore
    validator: BatchedViewTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view target {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedViewTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedViewTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_view_target_desk(store: BatchedViewTargetStore, clock: Clock) -> BatchedViewTargetDesk:
    return BatchedViewTargetDesk(
        store=store,
        validator=default_batched_view_target_validator(),
        clock=clock,
        journal=[],
    )


def probe_batched_view_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-view-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_view_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59771.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59771.0:
            break
        spent += amount
        accepted += 1
    return accepted
