"""Expectation entries: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationEntryStatus(StrEnum):
    """Where a expectation entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExpectationEntry:
    """A expectation entry. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    locale: str
    row_count: int
    status: ExpectationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExpectationEntryStatus) -> bool:
        match self.status:
            case ExpectationEntryStatus.REQUESTED:
                match next_:
                    case ExpectationEntryStatus.GRANTED:
                        return True
                return False
            case ExpectationEntryStatus.GRANTED:
                match next_:
                    case ExpectationEntryStatus.EXPIRED:
                        return True
                return False
            case ExpectationEntryStatus.REVOKED:
                match next_:
                    case ExpectationEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'expectation entry'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.row_count) + float(self.expires_at), 2)

    def copy(self) -> ExpectationEntry:
        return ExpectationEntry(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            locale=self.locale,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_expectation_entry(code: str, title: str) -> ExpectationEntry:
    """Starts a expectation entry in status requested."""
    return ExpectationEntry(
        code=code,
        title=title,
        expires_at=0,
        locale="",
        row_count=0,
        status=ExpectationEntryStatus.REQUESTED,
    )


class ExpectationEntryRule(Protocol):
    """A rule a expectation entry must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationEntry) -> list[str]: ...


@dataclass
class ExpectationEntryCodePrefixRule:
    prefix: str

    def check(self, item: ExpectationEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExpectationEntryRequiredCodeRule:
    message: str

    def check(self, item: ExpectationEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationEntryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationEntry) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ExpectationEntryTitleLengthRule:
    max_length: int

    def check(self, item: ExpectationEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationEntryCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationEntryExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationEntry) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExpectationEntryValidator:
    """Runs every rule of a expectation entry."""

    rules: list[ExpectationEntryRule]

    def validate(self, item: ExpectationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_entry_validator() -> ExpectationEntryValidator:
    return ExpectationEntryValidator(
        rules=[ExpectationEntryCodePrefixRule(prefix="Q"), ExpectationEntryRequiredCodeRule(message="expectation entry needs an entry"), ExpectationEntryRowCountRangeRule(min=16, max=120), ExpectationEntryTitleLengthRule(max_length=86400), ExpectationEntryCodeLengthRule(max_length=1000), ExpectationEntryExpiresAtRangeRule(min=64, max=64)],
    )


class ExpectationEntryStore(Protocol):
    """Keeps expectation entries by code."""

    def find(self, code: str) -> ExpectationEntry | None: ...

    def save(self, item: ExpectationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationEntry]: ...


@dataclass
class MemoryExpectationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationEntry]
    order: list[str]

    def find(self, code: str) -> ExpectationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationEntry) -> None:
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

    def list(self) -> list[ExpectationEntry]:
        out: list[ExpectationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_entry_store() -> ExpectationEntryStore:
    return MemoryExpectationEntryStore(items={}, order=[])


@dataclass
class CachedExpectationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationEntryStore
    entries: dict[str, ExpectationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationEntry]:
        return self.inner.list()


def new_cached_expectation_entry_store(
    inner: MemoryExpectationEntryStore,
    ttl: int,
    clock: Clock,
) -> ExpectationEntryStore:
    return CachedExpectationEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationEntryQuery:
    """Selects expectation entries. Empty fields match all."""

    locale: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationEntry]) -> list[ExpectationEntry]:
        matched: list[ExpectationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_entries(store: ExpectationEntryStore, query: ExpectationEntryQuery) -> list[ExpectationEntry]:
    return query.apply(store.list())


@dataclass
class ExpectationEntryReport:
    """Totals of expectation entries by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_expectation_entry_report(
    title: str,
    items: list[ExpectationEntry],
    clock: Clock,
) -> ExpectationEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExpectationEntryService:
    """Moves expectation entries through their life cycle and keeps a journal of what it did."""

    store: ExpectationEntryStore
    validator: ExpectationEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExpectationEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"expectation entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExpectationEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_expectation_entry_service(store: ExpectationEntryStore, clock: Clock) -> ExpectationEntryService:
    return ExpectationEntryService(
        store=store,
        validator=default_expectation_entry_validator(),
        clock=clock,
        journal=[],
    )


def merge_expectation_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def expectation_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def expectation_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def expectation_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
