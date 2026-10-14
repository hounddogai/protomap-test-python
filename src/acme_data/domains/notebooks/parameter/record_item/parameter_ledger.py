"""Parameter ledgers: the record, its validation rules, stores, reports, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.snapshot_window.pending_snapshot_budget import (
    PendingSnapshotBudget,
    pending_snapshot_budget_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ParameterLedgerStatus(StrEnum):
    """Where a parameter ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterLedger:
    """The record of a parameter ledger and its current status."""

    code: str
    title: str
    created_at: int
    phone: str
    batch_size: int
    checksum: str
    status: ParameterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterLedgerStatus) -> bool:
        match self.status:
            case ParameterLedgerStatus.NEW:
                return next_ == ParameterLedgerStatus.QUEUED
            case ParameterLedgerStatus.QUEUED:
                match next_:
                    case ParameterLedgerStatus.FAILED:
                        return True
                return False
            case ParameterLedgerStatus.RUNNING:
                match next_:
                    case ParameterLedgerStatus.DONE:
                        return True
                return False
            case ParameterLedgerStatus.DONE:
                return next_ == ParameterLedgerStatus.FAILED
        return False

    def move_to(self, next_: ParameterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) * float(self.created_at), 2)

    def copy(self) -> ParameterLedger:
        return ParameterLedger(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            phone=self.phone,
            batch_size=self.batch_size,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_ledger(code: str, title: str) -> ParameterLedger:
    """Starts a parameter ledger in status new."""
    return ParameterLedger(
        code=code,
        title=title,
        created_at=0,
        phone="",
        batch_size=0,
        checksum="",
        status=ParameterLedgerStatus.NEW,
    )


class ParameterLedgerRule(Protocol):
    """A rule a parameter ledger must pass. Check returns its problems, or none."""

    def check(self, item: ParameterLedger) -> list[str]: ...


@dataclass
class ParameterLedgerBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ParameterLedger) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterLedgerAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ParameterLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is missing"]
        return []


@dataclass
class ParameterLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ParameterLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterLedgerRequiredChecksumRule:
    message: str

    def check(self, item: ParameterLedger) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterLedgerChecksumLengthRule:
    max_length: int

    def check(self, item: ParameterLedger) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterLedgerValidator:
    """Runs every rule of a parameter ledger."""

    rules: list[ParameterLedgerRule]

    def validate(self, item: ParameterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_ledger_validator() -> ParameterLedgerValidator:
    return ParameterLedgerValidator(
        rules=[ParameterLedgerBatchSizeRangeRule(min=32, max=86400), ParameterLedgerAllowedChecksumRule(allowed=["global", "primary", "lenient"]), ParameterLedgerCodePrefixRule(prefix="X"), ParameterLedgerRequiredChecksumRule(message="parameter ledger needs this field"), ParameterLedgerChecksumLengthRule(max_length=64)],
    )


class ParameterLedgerStore(Protocol):
    """Keeps parameter ledgers by code."""

    def find(self, code: str) -> ParameterLedger | None: ...

    def save(self, item: ParameterLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterLedger]: ...


@dataclass
class MemoryParameterLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterLedger]
    order: list[str]

    def find(self, code: str) -> ParameterLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterLedger) -> None:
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

    def list(self) -> list[ParameterLedger]:
        out: list[ParameterLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_ledger_store() -> ParameterLedgerStore:
    return MemoryParameterLedgerStore(items={}, order=[])


@dataclass
class CachedParameterLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterLedgerStore
    entries: dict[str, ParameterLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterLedger]:
        return self.inner.list()


def new_cached_parameter_ledger_store(
    inner: MemoryParameterLedgerStore,
    ttl: int,
    clock: Clock,
) -> ParameterLedgerStore:
    return CachedParameterLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterLedgerQuery:
    """Selects parameter ledgers. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterLedger]) -> list[ParameterLedger]:
        matched: list[ParameterLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_ledgers(store: ParameterLedgerStore, query: ParameterLedgerQuery) -> list[ParameterLedger]:
    return query.apply(store.list())


@dataclass
class ParameterLedgerReport:
    """Totals of parameter ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_parameter_ledger_report(title: str, items: list[ParameterLedger], clock: Clock) -> ParameterLedgerReport:
    groups: dict[str, list[ParameterLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return ParameterLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterLedgerService:
    """Moves parameter ledgers through their life cycle and keeps a journal of what it did."""

    store: ParameterLedgerStore
    validator: ParameterLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterLedgerStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterLedgerStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_parameter_ledger_service(store: ParameterLedgerStore, clock: Clock) -> ParameterLedgerService:
    return ParameterLedgerService(
        store=store,
        validator=default_parameter_ledger_validator(),
        clock=clock,
        journal=[],
    )


def normalize_parameter_ledger_code(code: str) -> str:
    """Puts a parameter ledger code in its canonical PL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PL-"):
        return clean
    return f"PL-{clean.replace(' ', '-')}"


def parameter_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85195.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85195.0:
            break
        spent += amount
        accepted += 1
    return accepted


def parameter_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_parameter_ledger(score: float) -> str:
    """Names the band a parameter ledger score falls in."""
    if score < 1.4:
        return "ok"
    if score < 5.7:
        return "elevated"
    if score < 11.9:
        return "critical"
    if score < 74.6:
        return "high"
    return "minimal"


def summarize_pending_snapshot_budgets_for_ledger(items: list[PendingSnapshotBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_parameter_ledgers_from_budget(items: list[PendingSnapshotBudget]) -> list[ParameterLedger]:
    out: list[ParameterLedger] = []
    for item in items:
        derived = new_parameter_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_parameter_ledger(item: ParameterLedger) -> float:
    return pending_snapshot_budget_weight(7, True)
