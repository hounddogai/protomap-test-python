"""Shadow ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ShadowLedgerStatus(StrEnum):
    """Where a shadow ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ShadowLedger:
    """The record of a shadow ledger and its current status."""

    code: str
    label: str
    approved: bool
    visible: bool
    job_id: str
    title: str
    quantity: int
    status: ShadowLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowLedgerStatus) -> bool:
        match self.status:
            case ShadowLedgerStatus.CREATED:
                return next_ == ShadowLedgerStatus.VALIDATED
            case ShadowLedgerStatus.VALIDATED:
                return next_ == ShadowLedgerStatus.RETIRED
            case ShadowLedgerStatus.PUBLISHED:
                return next_ == ShadowLedgerStatus.RETIRED
        return False

    def move_to(self, next_: ShadowLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ShadowLedger:
        return ShadowLedger(
            code=self.code,
            label=self.label,
            approved=self.approved,
            visible=self.visible,
            job_id=self.job_id,
            title=self.title,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_ledger(code: str, label: str) -> ShadowLedger:
    """Starts a shadow ledger in status created."""
    return ShadowLedger(
        code=code,
        label=label,
        approved=False,
        visible=False,
        job_id="",
        title="",
        quantity=0,
        status=ShadowLedgerStatus.CREATED,
    )


class ShadowLedgerRule(Protocol):
    """A rule a shadow ledger must pass. Check returns its problems, or none."""

    def check(self, item: ShadowLedger) -> list[str]: ...


@dataclass
class ShadowLedgerRequiredTitleRule:
    message: str

    def check(self, item: ShadowLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowLedgerRequiredCodeRule:
    message: str

    def check(self, item: ShadowLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ShadowLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: ShadowLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowLedgerValidator:
    """Runs every rule of a shadow ledger."""

    rules: list[ShadowLedgerRule]

    def validate(self, item: ShadowLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_ledger_validator() -> ShadowLedgerValidator:
    return ShadowLedgerValidator(
        rules=[ShadowLedgerRequiredTitleRule(message="shadow ledger needs a value"), ShadowLedgerRequiredCodeRule(message="shadow ledger needs a value"), ShadowLedgerCodeLengthRule(max_length=255), ShadowLedgerJobIdLengthRule(max_length=80)],
    )


class ShadowLedgerStore(Protocol):
    """Keeps shadow ledgers by code."""

    def find(self, code: str) -> ShadowLedger | None: ...

    def save(self, item: ShadowLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowLedger]: ...


@dataclass
class MemoryShadowLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowLedger]
    order: list[str]

    def find(self, code: str) -> ShadowLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowLedger) -> None:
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

    def list(self) -> list[ShadowLedger]:
        out: list[ShadowLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_ledger_store() -> ShadowLedgerStore:
    return MemoryShadowLedgerStore(items={}, order=[])


@dataclass
class CachedShadowLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowLedgerStore
    entries: dict[str, ShadowLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowLedger]:
        return self.inner.list()


def new_cached_shadow_ledger_store(inner: MemoryShadowLedgerStore, ttl: int, clock: Clock) -> ShadowLedgerStore:
    return CachedShadowLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowLedgerQuery:
    """Selects shadow ledgers. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowLedger]) -> list[ShadowLedger]:
        matched: list[ShadowLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_ledgers(store: ShadowLedgerStore, query: ShadowLedgerQuery) -> list[ShadowLedger]:
    return query.apply(store.list())


@dataclass
class ShadowLedgerView:
    """How screens and exports show a shadow ledger."""

    code_text: str
    label: str
    approved: str
    visible_text: str
    job_id: str
    title: str
    quantity: str
    status_label: str


def to_shadow_ledger_view(item: ShadowLedger) -> ShadowLedgerView:
    return ShadowLedgerView(
        code_text=truncate(item.code, 80),
        label=item.label,
        approved=f"{item.approved}",
        visible_text=f"{item.visible}",
        job_id=item.job_id,
        title=item.title,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_ledger_views(items: list[ShadowLedger]) -> list[ShadowLedgerView]:
    views: list[ShadowLedgerView] = []
    for item in items:
        views.append(to_shadow_ledger_view(item))
    return views


def sum_shadow_ledger_view(view: ShadowLedgerView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class ShadowLedgerDesk:
    """Moves shadow ledgers through their life cycle and keeps a journal of what it did."""

    store: ShadowLedgerStore
    validator: ShadowLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_shadow_ledger_desk(store: ShadowLedgerStore, clock: Clock) -> ShadowLedgerDesk:
    return ShadowLedgerDesk(store=store, validator=default_shadow_ledger_validator(), clock=clock, journal=[])


def shadow_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93972.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93972.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_shadow_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
