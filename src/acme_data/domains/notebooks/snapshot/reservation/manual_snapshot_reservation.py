"""Manual snapshot reservations: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualSnapshotReservationStatus(StrEnum):
    """Where a manual snapshot reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualSnapshotReservation:
    """A manual snapshot reservation. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    minimum: float
    summary: str
    ends_at: int
    region: str
    approved: bool
    name: str
    maximum: float
    status: ManualSnapshotReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualSnapshotReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualSnapshotReservationStatus) -> bool:
        match self.status:
            case ManualSnapshotReservationStatus.DRAFT:
                return next_ == ManualSnapshotReservationStatus.SUSPENDED
            case ManualSnapshotReservationStatus.PENDING:
                return next_ == ManualSnapshotReservationStatus.SUSPENDED or next_ == ManualSnapshotReservationStatus.CLOSED
            case ManualSnapshotReservationStatus.ACTIVE:
                return next_ == ManualSnapshotReservationStatus.SUSPENDED or next_ == ManualSnapshotReservationStatus.CLOSED
            case ManualSnapshotReservationStatus.SUSPENDED:
                return next_ == ManualSnapshotReservationStatus.CLOSED
        return False

    def move_to(self, next_: ManualSnapshotReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual snapshot reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.minimum + float(self.ends_at), 2)

    def copy(self) -> ManualSnapshotReservation:
        return ManualSnapshotReservation(
            code=self.code,
            title=self.title,
            notes=self.notes,
            minimum=self.minimum,
            summary=self.summary,
            ends_at=self.ends_at,
            region=self.region,
            approved=self.approved,
            name=self.name,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_snapshot_reservation(code: str, title: str) -> ManualSnapshotReservation:
    """Starts a manual snapshot reservation in status draft."""
    return ManualSnapshotReservation(
        code=code,
        title=title,
        notes="",
        minimum=0.0,
        summary="",
        ends_at=0,
        region="",
        approved=False,
        name="",
        maximum=0.0,
        status=ManualSnapshotReservationStatus.DRAFT,
    )


class ManualSnapshotReservationRule(Protocol):
    """A rule a manual snapshot reservation must pass. Check returns its problems, or none."""

    def check(self, item: ManualSnapshotReservation) -> list[str]: ...


@dataclass
class ManualSnapshotReservationRequiredCodeRule:
    message: str

    def check(self, item: ManualSnapshotReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualSnapshotReservationCodePrefixRule:
    prefix: str

    def check(self, item: ManualSnapshotReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualSnapshotReservationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualSnapshotReservation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ManualSnapshotReservationValidator:
    """Runs every rule of a manual snapshot reservation."""

    rules: list[ManualSnapshotReservationRule]

    def validate(self, item: ManualSnapshotReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualSnapshotReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualSnapshotReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_snapshot_reservation_validator() -> ManualSnapshotReservationValidator:
    return ManualSnapshotReservationValidator(
        rules=[ManualSnapshotReservationRequiredCodeRule(message="manual snapshot reservation needs this field"), ManualSnapshotReservationCodePrefixRule(prefix="Q"), ManualSnapshotReservationEndsAtRangeRule(min=16, max=64)],
    )


class ManualSnapshotReservationStore(Protocol):
    """Keeps manual snapshot reservations by code."""

    def find(self, code: str) -> ManualSnapshotReservation | None: ...

    def save(self, item: ManualSnapshotReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualSnapshotReservation]: ...


@dataclass
class MemoryManualSnapshotReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualSnapshotReservation]
    order: list[str]

    def find(self, code: str) -> ManualSnapshotReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualSnapshotReservation) -> None:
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

    def list(self) -> list[ManualSnapshotReservation]:
        out: list[ManualSnapshotReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_snapshot_reservation_store() -> ManualSnapshotReservationStore:
    return MemoryManualSnapshotReservationStore(items={}, order=[])


@dataclass
class CachedManualSnapshotReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualSnapshotReservationStore
    entries: dict[str, ManualSnapshotReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualSnapshotReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualSnapshotReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualSnapshotReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualSnapshotReservation]:
        return self.inner.list()


def new_cached_manual_snapshot_reservation_store(
    inner: MemoryManualSnapshotReservationStore,
    ttl: int,
    clock: Clock,
) -> ManualSnapshotReservationStore:
    return CachedManualSnapshotReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualSnapshotReservationQuery:
    """Selects manual snapshot reservations. Empty fields match all."""

    region: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualSnapshotReservation) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualSnapshotReservation]) -> list[ManualSnapshotReservation]:
        matched: list[ManualSnapshotReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_snapshot_reservations(
    store: ManualSnapshotReservationStore,
    query: ManualSnapshotReservationQuery,
) -> list[ManualSnapshotReservation]:
    return query.apply(store.list())


@dataclass
class ManualSnapshotReservationService:
    """Moves manual snapshot reservations through their life cycle and keeps a journal of what it did."""

    store: ManualSnapshotReservationStore
    validator: ManualSnapshotReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualSnapshotReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual snapshot reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualSnapshotReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_manual_snapshot_reservation_service(
    store: ManualSnapshotReservationStore,
    clock: Clock,
) -> ManualSnapshotReservationService:
    return ManualSnapshotReservationService(
        store=store,
        validator=default_manual_snapshot_reservation_validator(),
        clock=clock,
        journal=[],
    )


def merge_manual_snapshot_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_snapshot_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_snapshot_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40168.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40168.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_snapshot_reservation(score: float) -> str:
    """Names the band a manual snapshot reservation score falls in."""
    if score < 4.7:
        return "medium"
    if score < 67.2:
        return "elevated"
    return "critical"
