"""Batched warehouse credit entries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class BatchedWarehouseCreditEntryStatus(StrEnum):
    """Where a batched warehouse credit entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedWarehouseCreditEntry:
    """One batched warehouse credit entry, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    tags: list[str]
    dataset_id: str
    reviewer: str
    sample_rate: float
    status: BatchedWarehouseCreditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedWarehouseCreditEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedWarehouseCreditEntryStatus) -> bool:
        match self.status:
            case BatchedWarehouseCreditEntryStatus.IDLE:
                match next_:
                    case BatchedWarehouseCreditEntryStatus.DRAINING:
                        return True
                return False
            case BatchedWarehouseCreditEntryStatus.WARMING:
                return next_ == BatchedWarehouseCreditEntryStatus.READY or next_ == BatchedWarehouseCreditEntryStatus.STOPPED
            case BatchedWarehouseCreditEntryStatus.READY:
                return next_ == BatchedWarehouseCreditEntryStatus.STOPPED
            case BatchedWarehouseCreditEntryStatus.DRAINING:
                match next_:
                    case BatchedWarehouseCreditEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedWarehouseCreditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched warehouse credit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched warehouse credit entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.sample_rate - self.maximum, 2)

    def copy(self) -> BatchedWarehouseCreditEntry:
        return BatchedWarehouseCreditEntry(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            tags=self.tags,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_warehouse_credit_entry(code: str, title: str) -> BatchedWarehouseCreditEntry:
    """Starts a batched warehouse credit entry in status idle."""
    return BatchedWarehouseCreditEntry(
        code=code,
        title=title,
        maximum=0.0,
        tags=[],
        dataset_id="",
        reviewer="",
        sample_rate=0.0,
        status=BatchedWarehouseCreditEntryStatus.IDLE,
    )


class BatchedWarehouseCreditEntryRule(Protocol):
    """A rule a batched warehouse credit entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedWarehouseCreditEntry) -> list[str]: ...


@dataclass
class BatchedWarehouseCreditEntryRequiredTitleRule:
    message: str

    def check(self, item: BatchedWarehouseCreditEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedWarehouseCreditEntryRequiredCodeRule:
    message: str

    def check(self, item: BatchedWarehouseCreditEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedWarehouseCreditEntryDatasetIdLengthRule:
    max_length: int

    def check(self, item: BatchedWarehouseCreditEntry) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedWarehouseCreditEntryValidator:
    """Runs every rule of a batched warehouse credit entry."""

    rules: list[BatchedWarehouseCreditEntryRule]

    def validate(self, item: BatchedWarehouseCreditEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedWarehouseCreditEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedWarehouseCreditEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_warehouse_credit_entry_validator() -> BatchedWarehouseCreditEntryValidator:
    return BatchedWarehouseCreditEntryValidator(
        rules=[BatchedWarehouseCreditEntryRequiredTitleRule(message="batched warehouse credit entry needs this field"), BatchedWarehouseCreditEntryRequiredCodeRule(message="batched warehouse credit entry needs a value"), BatchedWarehouseCreditEntryDatasetIdLengthRule(max_length=32)],
    )


class BatchedWarehouseCreditEntryStore(Protocol):
    """Keeps batched warehouse credit entries by code."""

    def find(self, code: str) -> BatchedWarehouseCreditEntry | None: ...

    def save(self, item: BatchedWarehouseCreditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedWarehouseCreditEntry]: ...


@dataclass
class MemoryBatchedWarehouseCreditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedWarehouseCreditEntry]
    order: list[str]

    def find(self, code: str) -> BatchedWarehouseCreditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedWarehouseCreditEntry) -> None:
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

    def list(self) -> list[BatchedWarehouseCreditEntry]:
        out: list[BatchedWarehouseCreditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_warehouse_credit_entry_store() -> BatchedWarehouseCreditEntryStore:
    return MemoryBatchedWarehouseCreditEntryStore(items={}, order=[])


@dataclass
class CachedBatchedWarehouseCreditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedWarehouseCreditEntryStore
    entries: dict[str, BatchedWarehouseCreditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedWarehouseCreditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedWarehouseCreditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedWarehouseCreditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedWarehouseCreditEntry]:
        return self.inner.list()


def new_cached_batched_warehouse_credit_entry_store(
    inner: MemoryBatchedWarehouseCreditEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedWarehouseCreditEntryStore:
    return CachedBatchedWarehouseCreditEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedWarehouseCreditEntryQuery:
    """Selects batched warehouse credit entries. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedWarehouseCreditEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedWarehouseCreditEntry]) -> list[BatchedWarehouseCreditEntry]:
        matched: list[BatchedWarehouseCreditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_warehouse_credit_entries(
    store: BatchedWarehouseCreditEntryStore,
    query: BatchedWarehouseCreditEntryQuery,
) -> list[BatchedWarehouseCreditEntry]:
    return query.apply(store.list())


@dataclass
class BatchedWarehouseCreditEntryView:
    """How screens and exports show a batched warehouse credit entry."""

    code: str
    title_text: str
    maximum_text: str
    dataset_id: str
    reviewer: str
    sample_rate_text: str
    status_label: str


def to_batched_warehouse_credit_entry_view(item: BatchedWarehouseCreditEntry) -> BatchedWarehouseCreditEntryView:
    return BatchedWarehouseCreditEntryView(
        code=item.code,
        title_text=item.title,
        maximum_text=format(item.maximum, ".2f"),
        dataset_id=truncate(item.dataset_id, 64),
        reviewer=item.reviewer,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_warehouse_credit_entry_views(
    items: list[BatchedWarehouseCreditEntry],
) -> list[BatchedWarehouseCreditEntryView]:
    views: list[BatchedWarehouseCreditEntryView] = []
    for item in items:
        views.append(to_batched_warehouse_credit_entry_view(item))
    return views


def sum_batched_warehouse_credit_entry_view(view: BatchedWarehouseCreditEntryView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_maximum + parsed_sample_rate


@dataclass
class BatchedWarehouseCreditEntryDesk:
    """Moves batched warehouse credit entries through their life cycle and keeps a journal of what it did."""

    store: BatchedWarehouseCreditEntryStore
    validator: BatchedWarehouseCreditEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedWarehouseCreditEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched warehouse credit entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedWarehouseCreditEntryStatus.STOPPED)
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


def new_batched_warehouse_credit_entry_desk(
    store: BatchedWarehouseCreditEntryStore,
    clock: Clock,
) -> BatchedWarehouseCreditEntryDesk:
    return BatchedWarehouseCreditEntryDesk(
        store=store,
        validator=default_batched_warehouse_credit_entry_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_warehouse_credit_entry_code(code: str) -> str:
    """Puts a batched warehouse credit entry code in its canonical BWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BWCE-"):
        return clean
    return f"BWCE-{clean.replace(' ', '-')}"


def batched_warehouse_credit_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
