"""Default audit ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.agreement.capped_access_request_agreement import (
    classify_capped_access_request_agreement,
)
from acme_data.domains.governance.access_request.agreement.regional_access_request_entry import (
    RegionalAccessRequestEntry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultAuditLedgerStatus(StrEnum):
    """Where a default audit ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultAuditLedger:
    """A default audit ledger as the audit team keeps it."""

    code: str
    label: str
    category: str
    quantity: int
    minimum: float
    locale: str
    status: DefaultAuditLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditLedgerStatus) -> bool:
        match self.status:
            case DefaultAuditLedgerStatus.PROPOSED:
                match next_:
                    case DefaultAuditLedgerStatus.APPROVED:
                        return True
                return False
            case DefaultAuditLedgerStatus.APPROVED:
                return next_ == DefaultAuditLedgerStatus.WITHDRAWN
            case DefaultAuditLedgerStatus.REJECTED:
                return next_ == DefaultAuditLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultAuditLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(self.minimum - float(self.quantity), 2)

    def copy(self) -> DefaultAuditLedger:
        return DefaultAuditLedger(
            code=self.code,
            label=self.label,
            category=self.category,
            quantity=self.quantity,
            minimum=self.minimum,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_audit_ledger(code: str, label: str) -> DefaultAuditLedger:
    """Starts a default audit ledger in status proposed."""
    return DefaultAuditLedger(
        code=code,
        label=label,
        category="",
        quantity=0,
        minimum=0.0,
        locale="",
        status=DefaultAuditLedgerStatus.PROPOSED,
    )


class DefaultAuditLedgerRule(Protocol):
    """A rule a default audit ledger must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditLedger) -> list[str]: ...


@dataclass
class DefaultAuditLedgerRequiredCategoryRule:
    message: str

    def check(self, item: DefaultAuditLedger) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditLedgerCodeLengthRule:
    max_length: int

    def check(self, item: DefaultAuditLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultAuditLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class DefaultAuditLedgerLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultAuditLedger) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditLedgerMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultAuditLedger) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultAuditLedgerRequiredLocaleRule:
    message: str

    def check(self, item: DefaultAuditLedger) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditLedgerValidator:
    """Runs every rule of a default audit ledger."""

    rules: list[DefaultAuditLedgerRule]

    def validate(self, item: DefaultAuditLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultAuditLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_ledger_validator() -> DefaultAuditLedgerValidator:
    return DefaultAuditLedgerValidator(
        rules=[DefaultAuditLedgerRequiredCategoryRule(message="default audit ledger needs this field"), DefaultAuditLedgerCodeLengthRule(max_length=64), DefaultAuditLedgerAllowedLabelRule(allowed=[]), DefaultAuditLedgerLocaleLengthRule(max_length=120), DefaultAuditLedgerMinimumRangeRule(min=6.9, max=4628.9), DefaultAuditLedgerRequiredLocaleRule(message="default audit ledger needs a value")],
    )


class DefaultAuditLedgerStore(Protocol):
    """Keeps default audit ledgers by code."""

    def find(self, code: str) -> DefaultAuditLedger | None: ...

    def save(self, item: DefaultAuditLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditLedger]: ...


@dataclass
class MemoryDefaultAuditLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditLedger]
    order: list[str]

    def find(self, code: str) -> DefaultAuditLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditLedger) -> None:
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

    def list(self) -> list[DefaultAuditLedger]:
        out: list[DefaultAuditLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_ledger_store() -> DefaultAuditLedgerStore:
    return MemoryDefaultAuditLedgerStore(items={}, order=[])


@dataclass
class CachedDefaultAuditLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditLedgerStore
    entries: dict[str, DefaultAuditLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditLedger]:
        return self.inner.list()


def new_cached_default_audit_ledger_store(
    inner: MemoryDefaultAuditLedgerStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditLedgerStore:
    return CachedDefaultAuditLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAuditLedgerQuery:
    """Selects default audit ledgers. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditLedger]) -> list[DefaultAuditLedger]:
        matched: list[DefaultAuditLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_ledgers(
    store: DefaultAuditLedgerStore,
    query: DefaultAuditLedgerQuery,
) -> list[DefaultAuditLedger]:
    return query.apply(store.list())


@dataclass
class DefaultAuditLedgerView:
    """How screens and exports show a default audit ledger."""

    code_text: str
    label: str
    category_text: str
    quantity: str
    minimum: str
    locale: str
    status_label: str


def to_default_audit_ledger_view(item: DefaultAuditLedger) -> DefaultAuditLedgerView:
    return DefaultAuditLedgerView(
        code_text=item.code,
        label=item.label,
        category_text=item.category,
        quantity=str(item.quantity),
        minimum=format(item.minimum, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_default_audit_ledger_views(items: list[DefaultAuditLedger]) -> list[DefaultAuditLedgerView]:
    views: list[DefaultAuditLedgerView] = []
    for item in items:
        views.append(to_default_audit_ledger_view(item))
    return views


def sum_default_audit_ledger_view(view: DefaultAuditLedgerView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_minimum = float(view.minimum)
    return float(parsed_quantity) + parsed_minimum


@dataclass
class DefaultAuditLedgerReport:
    """Totals of default audit ledgers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_audit_ledger_report(
    title: str,
    items: list[DefaultAuditLedger],
    clock: Clock,
) -> DefaultAuditLedgerReport:
    groups: dict[str, list[DefaultAuditLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultAuditLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return DefaultAuditLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultAuditLedgerManager:
    """Moves default audit ledgers through their life cycle and keeps a journal of what it did."""

    store: DefaultAuditLedgerStore
    validator: DefaultAuditLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAuditLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAuditLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_default_audit_ledger_manager(store: DefaultAuditLedgerStore, clock: Clock) -> DefaultAuditLedgerManager:
    return DefaultAuditLedgerManager(
        store=store,
        validator=default_default_audit_ledger_validator(),
        clock=clock,
        journal=[],
    )


def normalize_default_audit_ledger_code(code: str) -> str:
    """Puts a default audit ledger code in its canonical DAL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DAL-"):
        return clean
    return f"DAL-{clean.replace(' ', '-')}"


def merge_default_audit_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_audit_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_access_request_entries_for_ledger(
    items: list[RegionalAccessRequestEntry],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_default_audit_ledgers_from_entry(items: list[RegionalAccessRequestEntry]) -> list[DefaultAuditLedger]:
    out: list[DefaultAuditLedger] = []
    for item in items:
        derived = new_default_audit_ledger(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_default_audit_ledger(item: DefaultAuditLedger) -> str:
    return classify_capped_access_request_agreement(item.effective_total())
