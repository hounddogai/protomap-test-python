"""Batched join path entries: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.manifests.cache_entry_item import CacheEntryItem
from acme_data.domains.semantic.cache_entry.manifests.manual_cache_entry_assignment import (
    classify_manual_cache_entry_assignment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedJoinPathEntryStatus(StrEnum):
    """Where a batched join path entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedJoinPathEntry:
    """One batched join path entry, with what the planners need to act on it."""

    code: str
    title: str
    accuracy: float
    source: str
    pinned: bool
    status: BatchedJoinPathEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedJoinPathEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedJoinPathEntryStatus) -> bool:
        match self.status:
            case BatchedJoinPathEntryStatus.PROPOSED:
                match next_:
                    case BatchedJoinPathEntryStatus.WITHDRAWN:
                        return True
                return False
            case BatchedJoinPathEntryStatus.APPROVED:
                match next_:
                    case BatchedJoinPathEntryStatus.REJECTED | BatchedJoinPathEntryStatus.WITHDRAWN:
                        return True
                return False
            case BatchedJoinPathEntryStatus.REJECTED:
                match next_:
                    case BatchedJoinPathEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedJoinPathEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched join path entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> BatchedJoinPathEntry:
        return BatchedJoinPathEntry(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            source=self.source,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_join_path_entry(code: str, title: str) -> BatchedJoinPathEntry:
    """Starts a batched join path entry in status proposed."""
    return BatchedJoinPathEntry(
        code=code,
        title=title,
        accuracy=0.0,
        source="",
        pinned=False,
        status=BatchedJoinPathEntryStatus.PROPOSED,
    )


class BatchedJoinPathEntryRule(Protocol):
    """A rule a batched join path entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedJoinPathEntry) -> list[str]: ...


@dataclass
class BatchedJoinPathEntryRequiredCodeRule:
    message: str

    def check(self, item: BatchedJoinPathEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathEntryAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedJoinPathEntry) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedJoinPathEntryRequiredSourceRule:
    message: str

    def check(self, item: BatchedJoinPathEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathEntryPinnedGuardRule:
    limit: float

    def check(self, item: BatchedJoinPathEntry) -> list[str]:
        if item.pinned and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedJoinPathEntryRequiredTitleRule:
    message: str

    def check(self, item: BatchedJoinPathEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedJoinPathEntryValidator:
    """Runs every rule of a batched join path entry."""

    rules: list[BatchedJoinPathEntryRule]

    def validate(self, item: BatchedJoinPathEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedJoinPathEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedJoinPathEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_join_path_entry_validator() -> BatchedJoinPathEntryValidator:
    return BatchedJoinPathEntryValidator(
        rules=[BatchedJoinPathEntryRequiredCodeRule(message="batched join path entry needs an entry"), BatchedJoinPathEntryAccuracyRangeRule(min=3.7, max=2521.5), BatchedJoinPathEntryRequiredSourceRule(message="batched join path entry needs this field"), BatchedJoinPathEntryPinnedGuardRule(limit=3.7), BatchedJoinPathEntryRequiredTitleRule(message="batched join path entry needs an entry")],
    )


class BatchedJoinPathEntryStore(Protocol):
    """Keeps batched join path entries by code."""

    def find(self, code: str) -> BatchedJoinPathEntry | None: ...

    def save(self, item: BatchedJoinPathEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedJoinPathEntry]: ...


@dataclass
class MemoryBatchedJoinPathEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedJoinPathEntry]
    order: list[str]

    def find(self, code: str) -> BatchedJoinPathEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedJoinPathEntry) -> None:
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

    def list(self) -> list[BatchedJoinPathEntry]:
        out: list[BatchedJoinPathEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_join_path_entry_store() -> BatchedJoinPathEntryStore:
    return MemoryBatchedJoinPathEntryStore(items={}, order=[])


@dataclass
class CachedBatchedJoinPathEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedJoinPathEntryStore
    entries: dict[str, BatchedJoinPathEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedJoinPathEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedJoinPathEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedJoinPathEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedJoinPathEntry]:
        return self.inner.list()


def new_cached_batched_join_path_entry_store(
    inner: MemoryBatchedJoinPathEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedJoinPathEntryStore:
    return CachedBatchedJoinPathEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedJoinPathEntryQuery:
    """Selects batched join path entries. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedJoinPathEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedJoinPathEntry]) -> list[BatchedJoinPathEntry]:
        matched: list[BatchedJoinPathEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_join_path_entries(
    store: BatchedJoinPathEntryStore,
    query: BatchedJoinPathEntryQuery,
) -> list[BatchedJoinPathEntry]:
    return query.apply(store.list())


@dataclass
class BatchedJoinPathEntryView:
    """How screens and exports show a batched join path entry."""

    code_text: str
    title_text: str
    accuracy_text: str
    source: str
    pinned_text: str
    status_label: str


def to_batched_join_path_entry_view(item: BatchedJoinPathEntry) -> BatchedJoinPathEntryView:
    return BatchedJoinPathEntryView(
        code_text=item.code,
        title_text=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        source=truncate(item.source, 120),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_join_path_entry_views(items: list[BatchedJoinPathEntry]) -> list[BatchedJoinPathEntryView]:
    views: list[BatchedJoinPathEntryView] = []
    for item in items:
        views.append(to_batched_join_path_entry_view(item))
    return views


def sum_batched_join_path_entry_view(view: BatchedJoinPathEntryView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    return parsed_accuracy


@dataclass
class BatchedJoinPathEntryWorkflow:
    """Moves batched join path entries through their life cycle and keeps a journal of what it did."""

    store: BatchedJoinPathEntryStore
    validator: BatchedJoinPathEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched join path entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedJoinPathEntryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched join path entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedJoinPathEntryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_batched_join_path_entry_workflow(
    store: BatchedJoinPathEntryStore,
    clock: Clock,
) -> BatchedJoinPathEntryWorkflow:
    return BatchedJoinPathEntryWorkflow(
        store=store,
        validator=default_batched_join_path_entry_validator(),
        clock=clock,
        journal=[],
    )


def batched_join_path_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_join_path_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 110.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 110.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_join_path_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_join_path_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-join-path-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cache_entry_items_for_entry(items: list[CacheEntryItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_join_path_entries_from_item(items: list[CacheEntryItem]) -> list[BatchedJoinPathEntry]:
    out: list[BatchedJoinPathEntry] = []
    for item in items:
        derived = new_batched_join_path_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_batched_join_path_entry(item: BatchedJoinPathEntry) -> str:
    return classify_manual_cache_entry_assignment(item.measured_value())
