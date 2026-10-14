"""Export ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExportLedgerStatus(StrEnum):
    """Where a export ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportLedger:
    """The record of a export ledger and its current status."""

    code: str
    name: str
    source: str
    quantity: int
    freshness_hours: int
    status: ExportLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportLedgerStatus) -> bool:
        match self.status:
            case ExportLedgerStatus.REQUESTED:
                match next_:
                    case ExportLedgerStatus.EXPIRED:
                        return True
                return False
            case ExportLedgerStatus.GRANTED:
                return next_ == ExportLedgerStatus.EXPIRED
            case ExportLedgerStatus.REVOKED:
                return next_ == ExportLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: ExportLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.quantity) - float(self.freshness_hours), 2)

    def copy(self) -> ExportLedger:
        return ExportLedger(
            code=self.code,
            name=self.name,
            source=self.source,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_export_ledger(code: str, name: str) -> ExportLedger:
    """Starts a export ledger in status requested."""
    return ExportLedger(
        code=code,
        name=name,
        source="",
        quantity=0,
        freshness_hours=0,
        status=ExportLedgerStatus.REQUESTED,
    )


class ExportLedgerRule(Protocol):
    """A rule a export ledger must pass. Check returns its problems, or none."""

    def check(self, item: ExportLedger) -> list[str]: ...


@dataclass
class ExportLedgerQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ExportLedger) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ExportLedgerFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ExportLedger) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ExportLedgerCodePrefixRule:
    prefix: str

    def check(self, item: ExportLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportLedgerRequiredNameRule:
    message: str

    def check(self, item: ExportLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportLedgerRequiredCodeRule:
    message: str

    def check(self, item: ExportLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ExportLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportLedgerValidator:
    """Runs every rule of a export ledger."""

    rules: list[ExportLedgerRule]

    def validate(self, item: ExportLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_ledger_validator() -> ExportLedgerValidator:
    return ExportLedgerValidator(
        rules=[ExportLedgerQuantityRangeRule(min=32, max=80), ExportLedgerFreshnessHoursRangeRule(min=32, max=86400), ExportLedgerCodePrefixRule(prefix="OPS"), ExportLedgerRequiredNameRule(message="export ledger needs a value"), ExportLedgerRequiredCodeRule(message="export ledger needs an entry"), ExportLedgerCodeLengthRule(max_length=86400)],
    )


class ExportLedgerStore(Protocol):
    """Keeps export ledgers by code."""

    def find(self, code: str) -> ExportLedger | None: ...

    def save(self, item: ExportLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportLedger]: ...


@dataclass
class MemoryExportLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportLedger]
    order: list[str]

    def find(self, code: str) -> ExportLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportLedger) -> None:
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

    def list(self) -> list[ExportLedger]:
        out: list[ExportLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_ledger_store() -> ExportLedgerStore:
    return MemoryExportLedgerStore(items={}, order=[])


@dataclass
class CachedExportLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportLedgerStore
    entries: dict[str, ExportLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportLedger]:
        return self.inner.list()


def new_cached_export_ledger_store(inner: MemoryExportLedgerStore, ttl: int, clock: Clock) -> ExportLedgerStore:
    return CachedExportLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportLedgerQuery:
    """Selects export ledgers. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportLedger) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportLedger]) -> list[ExportLedger]:
        matched: list[ExportLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_ledgers(store: ExportLedgerStore, query: ExportLedgerQuery) -> list[ExportLedger]:
    return query.apply(store.list())


@dataclass
class ExportLedgerView:
    """How screens and exports show a export ledger."""

    code_text: str
    name: str
    source: str
    quantity: str
    freshness_hours: str
    status_label: str


def to_export_ledger_view(item: ExportLedger) -> ExportLedgerView:
    return ExportLedgerView(
        code_text=item.code,
        name=item.name,
        source=truncate(item.source, 40),
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_export_ledger_views(items: list[ExportLedger]) -> list[ExportLedgerView]:
    views: list[ExportLedgerView] = []
    for item in items:
        views.append(to_export_ledger_view(item))
    return views


def sum_export_ledger_view(view: ExportLedgerView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_quantity) + float(parsed_freshness_hours)


@dataclass
class ExportLedgerCoordinator:
    """Moves export ledgers through their life cycle and keeps a journal of what it did."""

    store: ExportLedgerStore
    validator: ExportLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_export_ledger_coordinator(store: ExportLedgerStore, clock: Clock) -> ExportLedgerCoordinator:
    return ExportLedgerCoordinator(
        store=store,
        validator=default_export_ledger_validator(),
        clock=clock,
        journal=[],
    )


def probe_export_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def export_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
