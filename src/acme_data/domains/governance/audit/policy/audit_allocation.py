"""Audit allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditAllocationStatus(StrEnum):
    """Where a audit allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AuditAllocation:
    """The record of a audit allocation and its current status."""

    code: str
    title: str
    summary: str
    row_count: int
    category: str
    created_at: int
    drift: float
    name: str
    status: AuditAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AuditAllocationStatus) -> bool:
        match self.status:
            case AuditAllocationStatus.DRAFT:
                match next_:
                    case AuditAllocationStatus.ACTIVE | AuditAllocationStatus.CLOSED:
                        return True
                return False
            case AuditAllocationStatus.PENDING:
                return next_ == AuditAllocationStatus.CLOSED
            case AuditAllocationStatus.ACTIVE:
                return next_ == AuditAllocationStatus.CLOSED
            case AuditAllocationStatus.SUSPENDED:
                match next_:
                    case AuditAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'audit allocation'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.row_count) * self.drift, 2)

    def copy(self) -> AuditAllocation:
        return AuditAllocation(
            code=self.code,
            title=self.title,
            summary=self.summary,
            row_count=self.row_count,
            category=self.category,
            created_at=self.created_at,
            drift=self.drift,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_audit_allocation(code: str, title: str) -> AuditAllocation:
    """Starts a audit allocation in status draft."""
    return AuditAllocation(
        code=code,
        title=title,
        summary="",
        row_count=0,
        category="",
        created_at=0,
        drift=0.0,
        name="",
        status=AuditAllocationStatus.DRAFT,
    )


class AuditAllocationRule(Protocol):
    """A rule a audit allocation must pass. Check returns its problems, or none."""

    def check(self, item: AuditAllocation) -> list[str]: ...


@dataclass
class AuditAllocationRequiredTitleRule:
    message: str

    def check(self, item: AuditAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditAllocationCodePrefixRule:
    prefix: str

    def check(self, item: AuditAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditAllocationDriftRangeRule:
    min: float
    max: float

    def check(self, item: AuditAllocation) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditAllocationValidator:
    """Runs every rule of a audit allocation."""

    rules: list[AuditAllocationRule]

    def validate(self, item: AuditAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_allocation_validator() -> AuditAllocationValidator:
    return AuditAllocationValidator(
        rules=[AuditAllocationRequiredTitleRule(message="audit allocation needs an entry"), AuditAllocationCodePrefixRule(prefix="REF"), AuditAllocationDriftRangeRule(min=2.7, max=2606.2)],
    )


class AuditAllocationStore(Protocol):
    """Keeps audit allocations by code."""

    def find(self, code: str) -> AuditAllocation | None: ...

    def save(self, item: AuditAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditAllocation]: ...


@dataclass
class MemoryAuditAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditAllocation]
    order: list[str]

    def find(self, code: str) -> AuditAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditAllocation) -> None:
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

    def list(self) -> list[AuditAllocation]:
        out: list[AuditAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_allocation_store() -> AuditAllocationStore:
    return MemoryAuditAllocationStore(items={}, order=[])


@dataclass
class CachedAuditAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditAllocationStore
    entries: dict[str, AuditAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditAllocation]:
        return self.inner.list()


def new_cached_audit_allocation_store(
    inner: MemoryAuditAllocationStore,
    ttl: int,
    clock: Clock,
) -> AuditAllocationStore:
    return CachedAuditAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditAllocationQuery:
    """Selects audit allocations. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditAllocation]) -> list[AuditAllocation]:
        matched: list[AuditAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_allocations(store: AuditAllocationStore, query: AuditAllocationQuery) -> list[AuditAllocation]:
    return query.apply(store.list())


@dataclass
class AuditAllocationView:
    """How screens and exports show a audit allocation."""

    code: str
    title: str
    summary: str
    row_count: str
    category: str
    created_at: str
    drift: str
    name: str
    status_label: str


def to_audit_allocation_view(item: AuditAllocation) -> AuditAllocationView:
    return AuditAllocationView(
        code=truncate(item.code, 120),
        title=item.title,
        summary=item.summary,
        row_count=str(item.row_count),
        category=truncate(item.category, 64),
        created_at=str(item.created_at),
        drift=format(item.drift, ".2f"),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_audit_allocation_views(items: list[AuditAllocation]) -> list[AuditAllocationView]:
    views: list[AuditAllocationView] = []
    for item in items:
        views.append(to_audit_allocation_view(item))
    return views


def sum_audit_allocation_view(view: AuditAllocationView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at)
    parsed_drift = float(view.drift)
    return float(parsed_row_count) + float(parsed_created_at) + parsed_drift


@dataclass
class AuditAllocationService:
    """Moves audit allocations through their life cycle and keeps a journal of what it did."""

    store: AuditAllocationStore
    validator: AuditAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_allocation_service(store: AuditAllocationStore, clock: Clock) -> AuditAllocationService:
    return AuditAllocationService(
        store=store,
        validator=default_audit_allocation_validator(),
        clock=clock,
        journal=[],
    )


def audit_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_audit_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def audit_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_audit_allocation_code(code: str) -> str:
    """Puts a audit allocation code in its canonical AA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AA-"):
        return clean
    return f"AA-{clean.replace(' ', '-')}"
