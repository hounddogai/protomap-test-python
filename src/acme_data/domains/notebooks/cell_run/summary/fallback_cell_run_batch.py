"""Fallback cell run batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class FallbackCellRunBatchStatus(StrEnum):
    """Where a fallback cell run batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackCellRunBatch:
    """The record of a fallback cell run batch and its current status."""

    code: str
    name: str
    contact_email: str
    reviewer: str
    unit: str
    owner_id: str
    channel: str
    capacity: int
    rate: float
    region: str
    minimum: float
    status: FallbackCellRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCellRunBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackCellRunBatchStatus) -> bool:
        match self.status:
            case FallbackCellRunBatchStatus.OPEN:
                return next_ == FallbackCellRunBatchStatus.REOPENED
            case FallbackCellRunBatchStatus.IN_REVIEW:
                return next_ == FallbackCellRunBatchStatus.RESOLVED or next_ == FallbackCellRunBatchStatus.REOPENED
            case FallbackCellRunBatchStatus.RESOLVED:
                return next_ == FallbackCellRunBatchStatus.REOPENED or next_ == FallbackCellRunBatchStatus.ARCHIVED
            case FallbackCellRunBatchStatus.REOPENED:
                return next_ == FallbackCellRunBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackCellRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cell run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) * self.minimum, 2)

    def copy(self) -> FallbackCellRunBatch:
        return FallbackCellRunBatch(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            reviewer=self.reviewer,
            unit=self.unit,
            owner_id=self.owner_id,
            channel=self.channel,
            capacity=self.capacity,
            rate=self.rate,
            region=self.region,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_cell_run_batch(code: str, name: str) -> FallbackCellRunBatch:
    """Starts a fallback cell run batch in status open."""
    return FallbackCellRunBatch(
        code=code,
        name=name,
        contact_email="",
        reviewer="",
        unit="",
        owner_id="",
        channel="",
        capacity=0,
        rate=0.0,
        region="",
        minimum=0.0,
        status=FallbackCellRunBatchStatus.OPEN,
    )


class FallbackCellRunBatchRule(Protocol):
    """A rule a fallback cell run batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCellRunBatch) -> list[str]: ...


@dataclass
class FallbackCellRunBatchContactEmailLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunBatch) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunBatchCodePrefixRule:
    prefix: str

    def check(self, item: FallbackCellRunBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackCellRunBatchNameLengthRule:
    max_length: int

    def check(self, item: FallbackCellRunBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCellRunBatchValidator:
    """Runs every rule of a fallback cell run batch."""

    rules: list[FallbackCellRunBatchRule]

    def validate(self, item: FallbackCellRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCellRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCellRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_cell_run_batch_validator() -> FallbackCellRunBatchValidator:
    return FallbackCellRunBatchValidator(
        rules=[FallbackCellRunBatchContactEmailLengthRule(max_length=64), FallbackCellRunBatchCodePrefixRule(prefix="X"), FallbackCellRunBatchNameLengthRule(max_length=86400)],
    )


class FallbackCellRunBatchStore(Protocol):
    """Keeps fallback cell run batches by code."""

    def find(self, code: str) -> FallbackCellRunBatch | None: ...

    def save(self, item: FallbackCellRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCellRunBatch]: ...


@dataclass
class MemoryFallbackCellRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCellRunBatch]
    order: list[str]

    def find(self, code: str) -> FallbackCellRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCellRunBatch) -> None:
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

    def list(self) -> list[FallbackCellRunBatch]:
        out: list[FallbackCellRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cell_run_batch_store() -> FallbackCellRunBatchStore:
    return MemoryFallbackCellRunBatchStore(items={}, order=[])


@dataclass
class CachedFallbackCellRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCellRunBatchStore
    entries: dict[str, FallbackCellRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCellRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCellRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCellRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCellRunBatch]:
        return self.inner.list()


def new_cached_fallback_cell_run_batch_store(
    inner: MemoryFallbackCellRunBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackCellRunBatchStore:
    return CachedFallbackCellRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCellRunBatchQuery:
    """Selects fallback cell run batches. Empty fields match all."""

    unit: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCellRunBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCellRunBatch]) -> list[FallbackCellRunBatch]:
        matched: list[FallbackCellRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cell_run_batches(
    store: FallbackCellRunBatchStore,
    query: FallbackCellRunBatchQuery,
) -> list[FallbackCellRunBatch]:
    return query.apply(store.list())


@dataclass
class FallbackCellRunBatchView:
    """How screens and exports show a fallback cell run batch."""

    code_text: str
    name_text: str
    contact_email: str
    reviewer: str
    unit_text: str
    owner_id_text: str
    channel: str
    capacity: str
    rate: str
    region: str
    minimum: str
    status_label: str


def to_fallback_cell_run_batch_view(item: FallbackCellRunBatch) -> FallbackCellRunBatchView:
    return FallbackCellRunBatchView(
        code_text=item.code,
        name_text=item.name,
        contact_email=item.contact_email,
        reviewer=item.reviewer,
        unit_text=item.unit,
        owner_id_text=truncate(item.owner_id, 40),
        channel=truncate(item.channel, 80),
        capacity=str(item.capacity),
        rate=format(item.rate, ".2f"),
        region=item.region,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_cell_run_batch_views(items: list[FallbackCellRunBatch]) -> list[FallbackCellRunBatchView]:
    views: list[FallbackCellRunBatchView] = []
    for item in items:
        views.append(to_fallback_cell_run_batch_view(item))
    return views


def sum_fallback_cell_run_batch_view(view: FallbackCellRunBatchView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_rate = float(view.rate)
    parsed_minimum = float(view.minimum)
    return float(parsed_capacity) + parsed_rate + parsed_minimum


@dataclass
class FallbackCellRunBatchDesk:
    """Moves fallback cell run batches through their life cycle and keeps a journal of what it did."""

    store: FallbackCellRunBatchStore
    validator: FallbackCellRunBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackCellRunBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback cell run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackCellRunBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_fallback_cell_run_batch_desk(store: FallbackCellRunBatchStore, clock: Clock) -> FallbackCellRunBatchDesk:
    return FallbackCellRunBatchDesk(
        store=store,
        validator=default_fallback_cell_run_batch_validator(),
        clock=clock,
        journal=[],
    )


def fallback_cell_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_cell_run_batch_code(code: str) -> str:
    """Puts a fallback cell run batch code in its canonical FCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCRB-"):
        return clean
    return f"FCRB-{clean.replace(' ', '-')}"
