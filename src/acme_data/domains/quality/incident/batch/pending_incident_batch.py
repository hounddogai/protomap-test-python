"""Pending incident batches: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingIncidentBatchStatus(StrEnum):
    """Where a pending incident batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingIncidentBatch:
    """The record of a pending incident batch and its current status."""

    code: str
    label: str
    accuracy: float
    revision: int
    starts_at: int
    window_days: int
    attributes: dict[str, str]
    bytes_scanned: int
    phone: str
    description: str
    grace_days: int
    status: PendingIncidentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentBatchStatus) -> bool:
        match self.status:
            case PendingIncidentBatchStatus.DRAFT:
                return next_ == PendingIncidentBatchStatus.CLOSED
            case PendingIncidentBatchStatus.PENDING:
                match next_:
                    case PendingIncidentBatchStatus.ACTIVE | PendingIncidentBatchStatus.CLOSED:
                        return True
                return False
            case PendingIncidentBatchStatus.ACTIVE:
                return next_ == PendingIncidentBatchStatus.CLOSED
            case PendingIncidentBatchStatus.SUSPENDED:
                return next_ == PendingIncidentBatchStatus.CLOSED
        return False

    def move_to(self, next_: PendingIncidentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.accuracy * float(self.bytes_scanned), 2)

    def copy(self) -> PendingIncidentBatch:
        return PendingIncidentBatch(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            revision=self.revision,
            starts_at=self.starts_at,
            window_days=self.window_days,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            phone=self.phone,
            description=self.description,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_incident_batch(code: str, label: str) -> PendingIncidentBatch:
    """Starts a pending incident batch in status draft."""
    return PendingIncidentBatch(
        code=code,
        label=label,
        accuracy=0.0,
        revision=0,
        starts_at=0,
        window_days=0,
        attributes={},
        bytes_scanned=0,
        phone="",
        description="",
        grace_days=0,
        status=PendingIncidentBatchStatus.DRAFT,
    )


class PendingIncidentBatchRule(Protocol):
    """A rule a pending incident batch must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentBatch) -> list[str]: ...


@dataclass
class PendingIncidentBatchAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: PendingIncidentBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is missing"]
        return []


@dataclass
class PendingIncidentBatchStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingIncidentBatch) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingIncidentBatchRequiredCodeRule:
    message: str

    def check(self, item: PendingIncidentBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentBatchRequiredDescriptionRule:
    message: str

    def check(self, item: PendingIncidentBatch) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentBatchValidator:
    """Runs every rule of a pending incident batch."""

    rules: list[PendingIncidentBatchRule]

    def validate(self, item: PendingIncidentBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingIncidentBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_batch_validator() -> PendingIncidentBatchValidator:
    return PendingIncidentBatchValidator(
        rules=[PendingIncidentBatchAllowedDescriptionRule(allowed=["tiered", "default"]), PendingIncidentBatchStartsAtRangeRule(min=120, max=120), PendingIncidentBatchRequiredCodeRule(message="pending incident batch needs a value"), PendingIncidentBatchRequiredDescriptionRule(message="pending incident batch needs an entry")],
    )


class PendingIncidentBatchStore(Protocol):
    """Keeps pending incident batches by code."""

    def find(self, code: str) -> PendingIncidentBatch | None: ...

    def save(self, item: PendingIncidentBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingIncidentBatch]: ...


@dataclass
class MemoryPendingIncidentBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingIncidentBatch]
    order: list[str]

    def find(self, code: str) -> PendingIncidentBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingIncidentBatch) -> None:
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

    def list(self) -> list[PendingIncidentBatch]:
        out: list[PendingIncidentBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_incident_batch_store() -> PendingIncidentBatchStore:
    return MemoryPendingIncidentBatchStore(items={}, order=[])


@dataclass
class CachedPendingIncidentBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingIncidentBatchStore
    entries: dict[str, PendingIncidentBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingIncidentBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingIncidentBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingIncidentBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingIncidentBatch]:
        return self.inner.list()


def new_cached_pending_incident_batch_store(
    inner: MemoryPendingIncidentBatchStore,
    ttl: int,
    clock: Clock,
) -> PendingIncidentBatchStore:
    return CachedPendingIncidentBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingIncidentBatchQuery:
    """Selects pending incident batches. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingIncidentBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingIncidentBatch]) -> list[PendingIncidentBatch]:
        matched: list[PendingIncidentBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_incident_batches(
    store: PendingIncidentBatchStore,
    query: PendingIncidentBatchQuery,
) -> list[PendingIncidentBatch]:
    return query.apply(store.list())


@dataclass
class PendingIncidentBatchReport:
    """Totals of pending incident batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_incident_batch_report(
    title: str,
    items: list[PendingIncidentBatch],
    clock: Clock,
) -> PendingIncidentBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingIncidentBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingIncidentBatchManager:
    """Moves pending incident batches through their life cycle and keeps a journal of what it did."""

    store: PendingIncidentBatchStore
    validator: PendingIncidentBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingIncidentBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending incident batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingIncidentBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_incident_batch_manager(
    store: PendingIncidentBatchStore,
    clock: Clock,
) -> PendingIncidentBatchManager:
    return PendingIncidentBatchManager(
        store=store,
        validator=default_pending_incident_batch_validator(),
        clock=clock,
        journal=[],
    )


def pending_incident_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 189.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 189.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_incident_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_incident_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
