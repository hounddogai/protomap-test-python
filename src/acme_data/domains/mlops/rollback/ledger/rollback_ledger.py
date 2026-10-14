"""Rollback ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RollbackLedgerStatus(StrEnum):
    """Where a rollback ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollbackLedger:
    """A rollback ledger as the rollback team keeps it."""

    code: str
    title: str
    timezone: str
    label: str
    checksum: str
    segment: str
    rate: float
    status: RollbackLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackLedgerStatus) -> bool:
        match self.status:
            case RollbackLedgerStatus.REQUESTED:
                return next_ == RollbackLedgerStatus.REVOKED
            case RollbackLedgerStatus.GRANTED:
                return next_ == RollbackLedgerStatus.REVOKED
            case RollbackLedgerStatus.REVOKED:
                return next_ == RollbackLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: RollbackLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rollback ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> RollbackLedger:
        return RollbackLedger(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            label=self.label,
            checksum=self.checksum,
            segment=self.segment,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rollback_ledger(code: str, title: str) -> RollbackLedger:
    """Starts a rollback ledger in status requested."""
    return RollbackLedger(
        code=code,
        title=title,
        timezone="",
        label="",
        checksum="",
        segment="",
        rate=0.0,
        status=RollbackLedgerStatus.REQUESTED,
    )


class RollbackLedgerRule(Protocol):
    """A rule a rollback ledger must pass. Check returns its problems, or none."""

    def check(self, item: RollbackLedger) -> list[str]: ...


@dataclass
class RollbackLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollbackLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class RollbackLedgerRequiredTimezoneRule:
    message: str

    def check(self, item: RollbackLedger) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackLedgerTitleLengthRule:
    max_length: int

    def check(self, item: RollbackLedger) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackLedgerRequiredCodeRule:
    message: str

    def check(self, item: RollbackLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackLedgerValidator:
    """Runs every rule of a rollback ledger."""

    rules: list[RollbackLedgerRule]

    def validate(self, item: RollbackLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_ledger_validator() -> RollbackLedgerValidator:
    return RollbackLedgerValidator(
        rules=[RollbackLedgerAllowedCodeRule(allowed=[]), RollbackLedgerRequiredTimezoneRule(message="rollback ledger needs a value"), RollbackLedgerTitleLengthRule(max_length=86400), RollbackLedgerRequiredCodeRule(message="rollback ledger needs an entry")],
    )


class RollbackLedgerStore(Protocol):
    """Keeps rollback ledgers by code."""

    def find(self, code: str) -> RollbackLedger | None: ...

    def save(self, item: RollbackLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackLedger]: ...


@dataclass
class MemoryRollbackLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackLedger]
    order: list[str]

    def find(self, code: str) -> RollbackLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackLedger) -> None:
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

    def list(self) -> list[RollbackLedger]:
        out: list[RollbackLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_ledger_store() -> RollbackLedgerStore:
    return MemoryRollbackLedgerStore(items={}, order=[])


@dataclass
class CachedRollbackLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackLedgerStore
    entries: dict[str, RollbackLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackLedger]:
        return self.inner.list()


def new_cached_rollback_ledger_store(
    inner: MemoryRollbackLedgerStore,
    ttl: int,
    clock: Clock,
) -> RollbackLedgerStore:
    return CachedRollbackLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackLedgerQuery:
    """Selects rollback ledgers. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackLedger]) -> list[RollbackLedger]:
        matched: list[RollbackLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_ledgers(store: RollbackLedgerStore, query: RollbackLedgerQuery) -> list[RollbackLedger]:
    return query.apply(store.list())


@dataclass
class RollbackLedgerView:
    """How screens and exports show a rollback ledger."""

    code: str
    title: str
    timezone: str
    label: str
    checksum_text: str
    segment: str
    rate_text: str
    status_label: str


def to_rollback_ledger_view(item: RollbackLedger) -> RollbackLedgerView:
    return RollbackLedgerView(
        code=truncate(item.code, 64),
        title=item.title,
        timezone=truncate(item.timezone, 40),
        label=item.label,
        checksum_text=truncate(item.checksum, 40),
        segment=truncate(item.segment, 40),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_ledger_views(items: list[RollbackLedger]) -> list[RollbackLedgerView]:
    views: list[RollbackLedgerView] = []
    for item in items:
        views.append(to_rollback_ledger_view(item))
    return views


def sum_rollback_ledger_view(view: RollbackLedgerView) -> float:
    parsed_rate = float(view.rate_text)
    return parsed_rate


@dataclass
class RollbackLedgerCoordinator:
    """Moves rollback ledgers through their life cycle and keeps a journal of what it did."""

    store: RollbackLedgerStore
    validator: RollbackLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_rollback_ledger_coordinator(store: RollbackLedgerStore, clock: Clock) -> RollbackLedgerCoordinator:
    return RollbackLedgerCoordinator(
        store=store,
        validator=default_rollback_ledger_validator(),
        clock=clock,
        journal=[],
    )


def rollback_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17196.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17196.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rollback_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_rollback_ledger_code(code: str) -> str:
    """Puts a rollback ledger code in its canonical RL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RL-"):
        return clean
    return f"RL-{clean.replace(' ', '-')}"
