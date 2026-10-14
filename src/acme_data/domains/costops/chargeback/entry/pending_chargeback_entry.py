"""Pending chargeback entries: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingChargebackEntryStatus(StrEnum):
    """Where a pending chargeback entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingChargebackEntry:
    """A pending chargeback entry. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    ceiling: float
    pinned: bool
    notes: str
    feature_name: str
    floor_value: float
    status: PendingChargebackEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingChargebackEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingChargebackEntryStatus) -> bool:
        match self.status:
            case PendingChargebackEntryStatus.OPEN:
                match next_:
                    case PendingChargebackEntryStatus.ARCHIVED:
                        return True
                return False
            case PendingChargebackEntryStatus.IN_REVIEW:
                match next_:
                    case PendingChargebackEntryStatus.RESOLVED | PendingChargebackEntryStatus.ARCHIVED:
                        return True
                return False
            case PendingChargebackEntryStatus.RESOLVED:
                match next_:
                    case PendingChargebackEntryStatus.REOPENED:
                        return True
                return False
            case PendingChargebackEntryStatus.REOPENED:
                return next_ == PendingChargebackEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingChargebackEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending chargeback entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending chargeback entry'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling - float(self.sequence), 2)

    def copy(self) -> PendingChargebackEntry:
        return PendingChargebackEntry(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            ceiling=self.ceiling,
            pinned=self.pinned,
            notes=self.notes,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_chargeback_entry(code: str, title: str) -> PendingChargebackEntry:
    """Starts a pending chargeback entry in status open."""
    return PendingChargebackEntry(
        code=code,
        title=title,
        sequence=0,
        ceiling=0.0,
        pinned=False,
        notes="",
        feature_name="",
        floor_value=0.0,
        status=PendingChargebackEntryStatus.OPEN,
    )


class PendingChargebackEntryRule(Protocol):
    """A rule a pending chargeback entry must pass. Check returns its problems, or none."""

    def check(self, item: PendingChargebackEntry) -> list[str]: ...


@dataclass
class PendingChargebackEntryRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingChargebackEntry) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingChargebackEntryTitleLengthRule:
    max_length: int

    def check(self, item: PendingChargebackEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingChargebackEntrySequenceRangeRule:
    min: int
    max: int

    def check(self, item: PendingChargebackEntry) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PendingChargebackEntryValidator:
    """Runs every rule of a pending chargeback entry."""

    rules: list[PendingChargebackEntryRule]

    def validate(self, item: PendingChargebackEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingChargebackEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingChargebackEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_chargeback_entry_validator() -> PendingChargebackEntryValidator:
    return PendingChargebackEntryValidator(
        rules=[PendingChargebackEntryRequiredFeatureNameRule(message="pending chargeback entry needs an entry"), PendingChargebackEntryTitleLengthRule(max_length=1000), PendingChargebackEntrySequenceRangeRule(min=16, max=86400)],
    )


class PendingChargebackEntryStore(Protocol):
    """Keeps pending chargeback entries by code."""

    def find(self, code: str) -> PendingChargebackEntry | None: ...

    def save(self, item: PendingChargebackEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingChargebackEntry]: ...


@dataclass
class MemoryPendingChargebackEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingChargebackEntry]
    order: list[str]

    def find(self, code: str) -> PendingChargebackEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingChargebackEntry) -> None:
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

    def list(self) -> list[PendingChargebackEntry]:
        out: list[PendingChargebackEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_chargeback_entry_store() -> PendingChargebackEntryStore:
    return MemoryPendingChargebackEntryStore(items={}, order=[])


@dataclass
class CachedPendingChargebackEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingChargebackEntryStore
    entries: dict[str, PendingChargebackEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingChargebackEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingChargebackEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingChargebackEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingChargebackEntry]:
        return self.inner.list()


def new_cached_pending_chargeback_entry_store(
    inner: MemoryPendingChargebackEntryStore,
    ttl: int,
    clock: Clock,
) -> PendingChargebackEntryStore:
    return CachedPendingChargebackEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingChargebackEntryQuery:
    """Selects pending chargeback entries. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingChargebackEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingChargebackEntry]) -> list[PendingChargebackEntry]:
        matched: list[PendingChargebackEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_chargeback_entries(
    store: PendingChargebackEntryStore,
    query: PendingChargebackEntryQuery,
) -> list[PendingChargebackEntry]:
    return query.apply(store.list())


@dataclass
class PendingChargebackEntryReport:
    """Totals of pending chargeback entries by title."""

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


def build_pending_chargeback_entry_report(
    title: str,
    items: list[PendingChargebackEntry],
    clock: Clock,
) -> PendingChargebackEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingChargebackEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_chargeback_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88516.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88516.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_chargeback_entry_code(code: str) -> str:
    """Puts a pending chargeback entry code in its canonical PCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCE-"):
        return clean
    return f"PCE-{clean.replace(' ', '-')}"


def pending_chargeback_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_chargeback_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
