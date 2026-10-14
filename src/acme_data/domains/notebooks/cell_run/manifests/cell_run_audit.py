"""Cell run audits: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.allocation.export_allocation import (
    ExportAllocation,
    export_allocation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunAuditStatus(StrEnum):
    """Where a cell run audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunAudit:
    """One cell run audit, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    active: bool
    starts_at: int
    label: str
    timezone: str
    status: CellRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunAuditStatus) -> bool:
        match self.status:
            case CellRunAuditStatus.DRAFT:
                match next_:
                    case CellRunAuditStatus.CLOSED:
                        return True
                return False
            case CellRunAuditStatus.PENDING:
                match next_:
                    case CellRunAuditStatus.ACTIVE:
                        return True
                return False
            case CellRunAuditStatus.ACTIVE:
                return next_ == CellRunAuditStatus.SUSPENDED
            case CellRunAuditStatus.SUSPENDED:
                match next_:
                    case CellRunAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'cell run audit'} {self.code}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> CellRunAudit:
        return CellRunAudit(
            code=self.code,
            title=self.title,
            locale=self.locale,
            active=self.active,
            starts_at=self.starts_at,
            label=self.label,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cell_run_audit(code: str, title: str) -> CellRunAudit:
    """Starts a cell run audit in status draft."""
    return CellRunAudit(
        code=code,
        title=title,
        locale="",
        active=False,
        starts_at=0,
        label="",
        timezone="",
        status=CellRunAuditStatus.DRAFT,
    )


class CellRunAuditRule(Protocol):
    """A rule a cell run audit must pass. Check returns its problems, or none."""

    def check(self, item: CellRunAudit) -> list[str]: ...


@dataclass
class CellRunAuditActiveGuardRule:
    limit: int

    def check(self, item: CellRunAudit) -> list[str]:
        if item.active and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while active"]
        return []


@dataclass
class CellRunAuditStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunAudit) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class CellRunAuditTitleLengthRule:
    max_length: int

    def check(self, item: CellRunAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAuditValidator:
    """Runs every rule of a cell run audit."""

    rules: list[CellRunAuditRule]

    def validate(self, item: CellRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_audit_validator() -> CellRunAuditValidator:
    return CellRunAuditValidator(
        rules=[CellRunAuditActiveGuardRule(limit=64), CellRunAuditStartsAtRangeRule(min=16, max=64), CellRunAuditTitleLengthRule(max_length=86400)],
    )


class CellRunAuditStore(Protocol):
    """Keeps cell run audits by code."""

    def find(self, code: str) -> CellRunAudit | None: ...

    def save(self, item: CellRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunAudit]: ...


@dataclass
class MemoryCellRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunAudit]
    order: list[str]

    def find(self, code: str) -> CellRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunAudit) -> None:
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

    def list(self) -> list[CellRunAudit]:
        out: list[CellRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_audit_store() -> CellRunAuditStore:
    return MemoryCellRunAuditStore(items={}, order=[])


@dataclass
class CachedCellRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunAuditStore
    entries: dict[str, CellRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunAudit]:
        return self.inner.list()


def new_cached_cell_run_audit_store(inner: MemoryCellRunAuditStore, ttl: int, clock: Clock) -> CellRunAuditStore:
    return CachedCellRunAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunAuditQuery:
    """Selects cell run audits. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunAudit) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunAudit]) -> list[CellRunAudit]:
        matched: list[CellRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_audits(store: CellRunAuditStore, query: CellRunAuditQuery) -> list[CellRunAudit]:
    return query.apply(store.list())


@dataclass
class CellRunAuditCoordinator:
    """Moves cell run audits through their life cycle and keeps a journal of what it did."""

    store: CellRunAuditStore
    validator: CellRunAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_cell_run_audit_coordinator(store: CellRunAuditStore, clock: Clock) -> CellRunAuditCoordinator:
    return CellRunAuditCoordinator(
        store=store,
        validator=default_cell_run_audit_validator(),
        clock=clock,
        journal=[],
    )


def probe_cell_run_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def cell_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_export_allocations_for_audit(items: list[ExportAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_cell_run_audits_from_allocation(items: list[ExportAllocation]) -> list[CellRunAudit]:
    out: list[CellRunAudit] = []
    for item in items:
        derived = new_cell_run_audit(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_cell_run_audit(item: CellRunAudit) -> float:
    return export_allocation_weight(9, True)
