"""Pending cursor batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingCursorBatchStatus(StrEnum):
    """Where a pending cursor batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCursorBatch:
    """The record of a pending cursor batch and its current status."""

    code: str
    title: str
    partition: str
    source: str
    ceiling: float
    label: str
    status: PendingCursorBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCursorBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCursorBatchStatus) -> bool:
        match self.status:
            case PendingCursorBatchStatus.PROPOSED:
                match next_:
                    case PendingCursorBatchStatus.WITHDRAWN:
                        return True
                return False
            case PendingCursorBatchStatus.APPROVED:
                match next_:
                    case PendingCursorBatchStatus.REJECTED:
                        return True
                return False
            case PendingCursorBatchStatus.REJECTED:
                match next_:
                    case PendingCursorBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCursorBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cursor batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> PendingCursorBatch:
        return PendingCursorBatch(
            code=self.code,
            title=self.title,
            partition=self.partition,
            source=self.source,
            ceiling=self.ceiling,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_cursor_batch(code: str, title: str) -> PendingCursorBatch:
    """Starts a pending cursor batch in status proposed."""
    return PendingCursorBatch(
        code=code,
        title=title,
        partition="",
        source="",
        ceiling=0.0,
        label="",
        status=PendingCursorBatchStatus.PROPOSED,
    )


class PendingCursorBatchRule(Protocol):
    """A rule a pending cursor batch must pass. Check returns its problems, or none."""

    def check(self, item: PendingCursorBatch) -> list[str]: ...


@dataclass
class PendingCursorBatchRequiredTitleRule:
    message: str

    def check(self, item: PendingCursorBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCursorBatchTitleLengthRule:
    max_length: int

    def check(self, item: PendingCursorBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCursorBatchSourceLengthRule:
    max_length: int

    def check(self, item: PendingCursorBatch) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCursorBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingCursorBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class PendingCursorBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingCursorBatch) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCursorBatchValidator:
    """Runs every rule of a pending cursor batch."""

    rules: list[PendingCursorBatchRule]

    def validate(self, item: PendingCursorBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCursorBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCursorBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cursor_batch_validator() -> PendingCursorBatchValidator:
    return PendingCursorBatchValidator(
        rules=[PendingCursorBatchRequiredTitleRule(message="pending cursor batch needs an entry"), PendingCursorBatchTitleLengthRule(max_length=120), PendingCursorBatchSourceLengthRule(max_length=32), PendingCursorBatchAllowedCodeRule(allowed=["scheduled"]), PendingCursorBatchCeilingRangeRule(min=1.5, max=785.7)],
    )


class PendingCursorBatchStore(Protocol):
    """Keeps pending cursor batches by code."""

    def find(self, code: str) -> PendingCursorBatch | None: ...

    def save(self, item: PendingCursorBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCursorBatch]: ...


@dataclass
class MemoryPendingCursorBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCursorBatch]
    order: list[str]

    def find(self, code: str) -> PendingCursorBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCursorBatch) -> None:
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

    def list(self) -> list[PendingCursorBatch]:
        out: list[PendingCursorBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cursor_batch_store() -> PendingCursorBatchStore:
    return MemoryPendingCursorBatchStore(items={}, order=[])


@dataclass
class CachedPendingCursorBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCursorBatchStore
    entries: dict[str, PendingCursorBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCursorBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCursorBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCursorBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCursorBatch]:
        return self.inner.list()


def new_cached_pending_cursor_batch_store(
    inner: MemoryPendingCursorBatchStore,
    ttl: int,
    clock: Clock,
) -> PendingCursorBatchStore:
    return CachedPendingCursorBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCursorBatchQuery:
    """Selects pending cursor batches. Empty fields match all."""

    source: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCursorBatch) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCursorBatch]) -> list[PendingCursorBatch]:
        matched: list[PendingCursorBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cursor_batches(
    store: PendingCursorBatchStore,
    query: PendingCursorBatchQuery,
) -> list[PendingCursorBatch]:
    return query.apply(store.list())


@dataclass
class PendingCursorBatchView:
    """How screens and exports show a pending cursor batch."""

    code: str
    title_text: str
    partition: str
    source: str
    ceiling: str
    label: str
    status_label: str


def to_pending_cursor_batch_view(item: PendingCursorBatch) -> PendingCursorBatchView:
    return PendingCursorBatchView(
        code=item.code,
        title_text=item.title,
        partition=truncate(item.partition, 80),
        source=item.source,
        ceiling=format(item.ceiling, ".2f"),
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cursor_batch_views(items: list[PendingCursorBatch]) -> list[PendingCursorBatchView]:
    views: list[PendingCursorBatchView] = []
    for item in items:
        views.append(to_pending_cursor_batch_view(item))
    return views


def sum_pending_cursor_batch_view(view: PendingCursorBatchView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class PendingCursorBatchService:
    """Moves pending cursor batches through their life cycle and keeps a journal of what it did."""

    store: PendingCursorBatchStore
    validator: PendingCursorBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCursorBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending cursor batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCursorBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_pending_cursor_batch_service(store: PendingCursorBatchStore, clock: Clock) -> PendingCursorBatchService:
    return PendingCursorBatchService(
        store=store,
        validator=default_pending_cursor_batch_validator(),
        clock=clock,
        journal=[],
    )


def normalize_pending_cursor_batch_code(code: str) -> str:
    """Puts a pending cursor batch code in its canonical PCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCB-"):
        return clean
    return f"PCB-{clean.replace(' ', '-')}"


def pending_cursor_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_cursor_batch(score: float) -> str:
    """Names the band a pending cursor batch score falls in."""
    if score < 9.1:
        return "watch"
    if score < 18.5:
        return "low"
    if score < 32.5:
        return "critical"
    if score < 74.0:
        return "minimal"
    return "high"


def pending_cursor_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
