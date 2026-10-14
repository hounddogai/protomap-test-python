"""Batched query cost schedules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedQueryCostScheduleStatus(StrEnum):
    """Where a batched query cost schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedQueryCostSchedule:
    """The record of a batched query cost schedule and its current status."""

    code: str
    label: str
    schema_version: int
    null_ratio: float
    tags: list[str]
    unit: str
    grace_days: int
    source: str
    status: BatchedQueryCostScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryCostScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryCostScheduleStatus) -> bool:
        match self.status:
            case BatchedQueryCostScheduleStatus.IDLE:
                match next_:
                    case BatchedQueryCostScheduleStatus.READY | BatchedQueryCostScheduleStatus.DRAINING:
                        return True
                return False
            case BatchedQueryCostScheduleStatus.WARMING:
                return next_ == BatchedQueryCostScheduleStatus.DRAINING
            case BatchedQueryCostScheduleStatus.READY:
                match next_:
                    case BatchedQueryCostScheduleStatus.DRAINING:
                        return True
                return False
            case BatchedQueryCostScheduleStatus.DRAINING:
                match next_:
                    case BatchedQueryCostScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedQueryCostScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query cost schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'batched query cost schedule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.grace_days) - self.null_ratio, 2)

    def copy(self) -> BatchedQueryCostSchedule:
        return BatchedQueryCostSchedule(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            null_ratio=self.null_ratio,
            tags=self.tags,
            unit=self.unit,
            grace_days=self.grace_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_query_cost_schedule(code: str, label: str) -> BatchedQueryCostSchedule:
    """Starts a batched query cost schedule in status idle."""
    return BatchedQueryCostSchedule(
        code=code,
        label=label,
        schema_version=0,
        null_ratio=0.0,
        tags=[],
        unit="",
        grace_days=0,
        source="",
        status=BatchedQueryCostScheduleStatus.IDLE,
    )


class BatchedQueryCostScheduleRule(Protocol):
    """A rule a batched query cost schedule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQueryCostSchedule) -> list[str]: ...


@dataclass
class BatchedQueryCostScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedQueryCostSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class BatchedQueryCostScheduleLabelLengthRule:
    max_length: int

    def check(self, item: BatchedQueryCostSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryCostScheduleCodeLengthRule:
    max_length: int

    def check(self, item: BatchedQueryCostSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryCostScheduleValidator:
    """Runs every rule of a batched query cost schedule."""

    rules: list[BatchedQueryCostScheduleRule]

    def validate(self, item: BatchedQueryCostSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedQueryCostSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQueryCostSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_query_cost_schedule_validator() -> BatchedQueryCostScheduleValidator:
    return BatchedQueryCostScheduleValidator(
        rules=[BatchedQueryCostScheduleAllowedCodeRule(allowed=["fallback", "rolling", "seasonal"]), BatchedQueryCostScheduleLabelLengthRule(max_length=1000), BatchedQueryCostScheduleCodeLengthRule(max_length=255)],
    )


class BatchedQueryCostScheduleStore(Protocol):
    """Keeps batched query cost schedules by code."""

    def find(self, code: str) -> BatchedQueryCostSchedule | None: ...

    def save(self, item: BatchedQueryCostSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQueryCostSchedule]: ...


@dataclass
class MemoryBatchedQueryCostScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQueryCostSchedule]
    order: list[str]

    def find(self, code: str) -> BatchedQueryCostSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQueryCostSchedule) -> None:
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

    def list(self) -> list[BatchedQueryCostSchedule]:
        out: list[BatchedQueryCostSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_query_cost_schedule_store() -> BatchedQueryCostScheduleStore:
    return MemoryBatchedQueryCostScheduleStore(items={}, order=[])


@dataclass
class CachedBatchedQueryCostScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQueryCostScheduleStore
    entries: dict[str, BatchedQueryCostSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQueryCostSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQueryCostSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQueryCostSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQueryCostSchedule]:
        return self.inner.list()


def new_cached_batched_query_cost_schedule_store(
    inner: MemoryBatchedQueryCostScheduleStore,
    ttl: int,
    clock: Clock,
) -> BatchedQueryCostScheduleStore:
    return CachedBatchedQueryCostScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQueryCostScheduleQuery:
    """Selects batched query cost schedules. Empty fields match all."""

    unit: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQueryCostSchedule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQueryCostSchedule]) -> list[BatchedQueryCostSchedule]:
        matched: list[BatchedQueryCostSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_query_cost_schedules(
    store: BatchedQueryCostScheduleStore,
    query: BatchedQueryCostScheduleQuery,
) -> list[BatchedQueryCostSchedule]:
    return query.apply(store.list())


@dataclass
class BatchedQueryCostScheduleCoordinator:
    """Moves batched query cost schedules through their life cycle and keeps a journal of what it did."""

    store: BatchedQueryCostScheduleStore
    validator: BatchedQueryCostScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query cost schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedQueryCostScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query cost schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedQueryCostScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_batched_query_cost_schedule_coordinator(
    store: BatchedQueryCostScheduleStore,
    clock: Clock,
) -> BatchedQueryCostScheduleCoordinator:
    return BatchedQueryCostScheduleCoordinator(
        store=store,
        validator=default_batched_query_cost_schedule_validator(),
        clock=clock,
        journal=[],
    )


def merge_batched_query_cost_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_query_cost_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
