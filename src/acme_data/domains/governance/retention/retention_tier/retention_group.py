"""Retention groups: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.window.retention_allocation import RetentionAllocation
from acme_data.domains.governance.retention.window.weighted_retention_summary import (
    weighted_retention_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RetentionGroupStatus(StrEnum):
    """Where a retention group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RetentionGroup:
    """The record of a retention group and its current status."""

    code: str
    title: str
    sequence: int
    schema_version: int
    tags: list[str]
    summary: str
    updated_at: int
    capacity: int
    status: RetentionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RetentionGroupStatus) -> bool:
        match self.status:
            case RetentionGroupStatus.NEW:
                return next_ == RetentionGroupStatus.QUEUED or next_ == RetentionGroupStatus.FAILED
            case RetentionGroupStatus.QUEUED:
                return next_ == RetentionGroupStatus.RUNNING
            case RetentionGroupStatus.RUNNING:
                return next_ == RetentionGroupStatus.DONE
            case RetentionGroupStatus.DONE:
                return next_ == RetentionGroupStatus.FAILED
        return False

    def move_to(self, next_: RetentionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.capacity) + float(self.updated_at), 2)

    def copy(self) -> RetentionGroup:
        return RetentionGroup(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            schema_version=self.schema_version,
            tags=self.tags,
            summary=self.summary,
            updated_at=self.updated_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_retention_group(code: str, title: str) -> RetentionGroup:
    """Starts a retention group in status new."""
    return RetentionGroup(
        code=code,
        title=title,
        sequence=0,
        schema_version=0,
        tags=[],
        summary="",
        updated_at=0,
        capacity=0,
        status=RetentionGroupStatus.NEW,
    )


class RetentionGroupRule(Protocol):
    """A rule a retention group must pass. Check returns its problems, or none."""

    def check(self, item: RetentionGroup) -> list[str]: ...


@dataclass
class RetentionGroupTitleLengthRule:
    max_length: int

    def check(self, item: RetentionGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionGroupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RetentionGroup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RetentionGroupRequiredSummaryRule:
    message: str

    def check(self, item: RetentionGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RetentionGroupRequiredCodeRule:
    message: str

    def check(self, item: RetentionGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionGroupCodePrefixRule:
    prefix: str

    def check(self, item: RetentionGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionGroupValidator:
    """Runs every rule of a retention group."""

    rules: list[RetentionGroupRule]

    def validate(self, item: RetentionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_group_validator() -> RetentionGroupValidator:
    return RetentionGroupValidator(
        rules=[RetentionGroupTitleLengthRule(max_length=120), RetentionGroupTagsLimitRule(max_count=32, banned=[]), RetentionGroupRequiredSummaryRule(message="retention group needs a value"), RetentionGroupAllowedCodeRule(allowed=[]), RetentionGroupRequiredCodeRule(message="retention group needs an entry"), RetentionGroupCodePrefixRule(prefix="X")],
    )


class RetentionGroupStore(Protocol):
    """Keeps retention groups by code."""

    def find(self, code: str) -> RetentionGroup | None: ...

    def save(self, item: RetentionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionGroup]: ...


@dataclass
class MemoryRetentionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionGroup]
    order: list[str]

    def find(self, code: str) -> RetentionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionGroup) -> None:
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

    def list(self) -> list[RetentionGroup]:
        out: list[RetentionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_group_store() -> RetentionGroupStore:
    return MemoryRetentionGroupStore(items={}, order=[])


@dataclass
class CachedRetentionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionGroupStore
    entries: dict[str, RetentionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionGroup]:
        return self.inner.list()


def new_cached_retention_group_store(
    inner: MemoryRetentionGroupStore,
    ttl: int,
    clock: Clock,
) -> RetentionGroupStore:
    return CachedRetentionGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionGroupQuery:
    """Selects retention groups. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionGroup]) -> list[RetentionGroup]:
        matched: list[RetentionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_groups(store: RetentionGroupStore, query: RetentionGroupQuery) -> list[RetentionGroup]:
    return query.apply(store.list())


class RetentionGroupAdjuster(Protocol):
    """One step of the retention group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionGroup, value: float) -> float: ...


@dataclass
class MinimumRetentionGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRetentionGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRetentionGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RetentionGroupEngine:
    """Runs the retention group steps in order and keeps a trace of each."""

    steps: list[RetentionGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RetentionGroup) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_retention_group_engine() -> RetentionGroupEngine:
    return RetentionGroupEngine(
        steps=[MinimumRetentionGroupAdjuster(minimum=16.1), RoundingRetentionGroupAdjuster(step=0.1), CapRetentionGroupAdjuster(cap=44242.0)],
        trace=[],
        floor=2.8,
        ceiling=43394.5,
    )


@dataclass
class RetentionGroupCoordinator:
    """Moves retention groups through their life cycle and keeps a journal of what it did."""

    store: RetentionGroupStore
    validator: RetentionGroupValidator
    clock: Clock
    journal: list[str]
    engine: RetentionGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention group {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_retention_group_coordinator(store: RetentionGroupStore, clock: Clock) -> RetentionGroupCoordinator:
    return RetentionGroupCoordinator(
        store=store,
        validator=default_retention_group_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_group_engine(),
    )


def merge_retention_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_retention_group_code(code: str) -> str:
    """Puts a retention group code in its canonical RG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RG-"):
        return clean
    return f"RG-{clean.replace(' ', '-')}"


def summarize_retention_allocations_for_group(items: list[RetentionAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_retention_groups_from_allocation(items: list[RetentionAllocation]) -> list[RetentionGroup]:
    out: list[RetentionGroup] = []
    for item in items:
        derived = new_retention_group(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_retention_group(item: RetentionGroup) -> str:
    return weighted_retention_summary_bucket(item.projected_value())
