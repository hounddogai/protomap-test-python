"""Audit slots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditSlotStatus(StrEnum):
    """Where a audit slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditSlot:
    """The record of a audit slot and its current status."""

    code: str
    label: str
    phone: str
    checksum: str
    expires_at: int
    retries: int
    quantity: int
    external_ref: str
    sequence: int
    owner_team: str
    accuracy: float
    status: AuditSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditSlotStatus) -> bool:
        match self.status:
            case AuditSlotStatus.DRAFT:
                return next_ == AuditSlotStatus.CLOSED
            case AuditSlotStatus.PENDING:
                return next_ == AuditSlotStatus.ACTIVE or next_ == AuditSlotStatus.SUSPENDED
            case AuditSlotStatus.ACTIVE:
                return next_ == AuditSlotStatus.SUSPENDED or next_ == AuditSlotStatus.CLOSED
            case AuditSlotStatus.SUSPENDED:
                match next_:
                    case AuditSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'audit slot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.accuracy * float(self.expires_at), 2)

    def copy(self) -> AuditSlot:
        return AuditSlot(
            code=self.code,
            label=self.label,
            phone=self.phone,
            checksum=self.checksum,
            expires_at=self.expires_at,
            retries=self.retries,
            quantity=self.quantity,
            external_ref=self.external_ref,
            sequence=self.sequence,
            owner_team=self.owner_team,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_slot(code: str, label: str) -> AuditSlot:
    """Starts a audit slot in status draft."""
    return AuditSlot(
        code=code,
        label=label,
        phone="",
        checksum="",
        expires_at=0,
        retries=0,
        quantity=0,
        external_ref="",
        sequence=0,
        owner_team="",
        accuracy=0.0,
        status=AuditSlotStatus.DRAFT,
    )


class AuditSlotRule(Protocol):
    """A rule a audit slot must pass. Check returns its problems, or none."""

    def check(self, item: AuditSlot) -> list[str]: ...


@dataclass
class AuditSlotCodeLengthRule:
    max_length: int

    def check(self, item: AuditSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditSlotRequiredChecksumRule:
    message: str

    def check(self, item: AuditSlot) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditSlotRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AuditSlot) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditSlotSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AuditSlot) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class AuditSlotValidator:
    """Runs every rule of a audit slot."""

    rules: list[AuditSlotRule]

    def validate(self, item: AuditSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_slot_validator() -> AuditSlotValidator:
    return AuditSlotValidator(
        rules=[AuditSlotCodeLengthRule(max_length=16), AuditSlotRequiredChecksumRule(message="audit slot needs this field"), AuditSlotRetriesRangeRule(min=16, max=3600), AuditSlotSequenceRangeRule(min=32, max=120)],
    )


class AuditSlotStore(Protocol):
    """Keeps audit slots by code."""

    def find(self, code: str) -> AuditSlot | None: ...

    def save(self, item: AuditSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditSlot]: ...


@dataclass
class MemoryAuditSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditSlot]
    order: list[str]

    def find(self, code: str) -> AuditSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditSlot) -> None:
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

    def list(self) -> list[AuditSlot]:
        out: list[AuditSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_slot_store() -> AuditSlotStore:
    return MemoryAuditSlotStore(items={}, order=[])


@dataclass
class CachedAuditSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditSlotStore
    entries: dict[str, AuditSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditSlot]:
        return self.inner.list()


def new_cached_audit_slot_store(inner: MemoryAuditSlotStore, ttl: int, clock: Clock) -> AuditSlotStore:
    return CachedAuditSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditSlotQuery:
    """Selects audit slots. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditSlot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditSlot]) -> list[AuditSlot]:
        matched: list[AuditSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_slots(store: AuditSlotStore, query: AuditSlotQuery) -> list[AuditSlot]:
    return query.apply(store.list())


@dataclass
class AuditSlotView:
    """How screens and exports show a audit slot."""

    code: str
    label_text: str
    phone: str
    checksum_text: str
    expires_at: str
    retries: str
    quantity: str
    external_ref_text: str
    sequence: str
    owner_team_text: str
    accuracy: str
    status_label: str


def to_audit_slot_view(item: AuditSlot) -> AuditSlotView:
    return AuditSlotView(
        code=truncate(item.code, 80),
        label_text=item.label,
        phone=item.phone,
        checksum_text=item.checksum,
        expires_at=str(item.expires_at),
        retries=str(item.retries),
        quantity=str(item.quantity),
        external_ref_text=item.external_ref,
        sequence=str(item.sequence),
        owner_team_text=item.owner_team,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_audit_slot_views(items: list[AuditSlot]) -> list[AuditSlotView]:
    views: list[AuditSlotView] = []
    for item in items:
        views.append(to_audit_slot_view(item))
    return views


def sum_audit_slot_view(view: AuditSlotView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_retries = int(view.retries)
    parsed_quantity = int(view.quantity)
    return float(parsed_expires_at) + float(parsed_retries) + float(parsed_quantity)


@dataclass
class AuditSlotCoordinator:
    """Moves audit slots through their life cycle and keeps a journal of what it did."""

    store: AuditSlotStore
    validator: AuditSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_slot_coordinator(store: AuditSlotStore, clock: Clock) -> AuditSlotCoordinator:
    return AuditSlotCoordinator(store=store, validator=default_audit_slot_validator(), clock=clock, journal=[])


def classify_audit_slot(score: float) -> str:
    """Names the band a audit slot score falls in."""
    if score < 13.4:
        return "high"
    if score < 33.1:
        return "low"
    if score < 33.5:
        return "watch"
    if score < 55.9:
        return "minimal"
    return "medium"


def audit_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_audit_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_audit_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
