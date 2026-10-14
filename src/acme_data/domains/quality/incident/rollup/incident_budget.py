"""Incident budgets: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.ledger.expectation_entry import ExpectationEntry
from acme_data.domains.quality.expectation.ledger.expectation_tier import expectation_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IncidentBudgetStatus(StrEnum):
    """Where a incident budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentBudget:
    """A incident budget. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    updated_at: int
    currency: str
    accuracy: float
    locale: str
    column: str
    bytes_scanned: int
    name: str
    status: IncidentBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentBudgetStatus) -> bool:
        match self.status:
            case IncidentBudgetStatus.PROPOSED:
                match next_:
                    case IncidentBudgetStatus.WITHDRAWN:
                        return True
                return False
            case IncidentBudgetStatus.APPROVED:
                match next_:
                    case IncidentBudgetStatus.WITHDRAWN:
                        return True
                return False
            case IncidentBudgetStatus.REJECTED:
                match next_:
                    case IncidentBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.updated_at) + float(self.bytes_scanned), 2)

    def copy(self) -> IncidentBudget:
        return IncidentBudget(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            currency=self.currency,
            accuracy=self.accuracy,
            locale=self.locale,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_incident_budget(code: str, label: str) -> IncidentBudget:
    """Starts a incident budget in status proposed."""
    return IncidentBudget(
        code=code,
        label=label,
        contact_email="",
        updated_at=0,
        currency="",
        accuracy=0.0,
        locale="",
        column="",
        bytes_scanned=0,
        name="",
        status=IncidentBudgetStatus.PROPOSED,
    )


class IncidentBudgetRule(Protocol):
    """A rule a incident budget must pass. Check returns its problems, or none."""

    def check(self, item: IncidentBudget) -> list[str]: ...


@dataclass
class IncidentBudgetCodePrefixRule:
    prefix: str

    def check(self, item: IncidentBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentBudgetRequiredLabelRule:
    message: str

    def check(self, item: IncidentBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentBudgetRequiredCodeRule:
    message: str

    def check(self, item: IncidentBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentBudgetCurrencyLengthRule:
    max_length: int

    def check(self, item: IncidentBudget) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentBudgetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: IncidentBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class IncidentBudgetLabelLengthRule:
    max_length: int

    def check(self, item: IncidentBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentBudgetValidator:
    """Runs every rule of a incident budget."""

    rules: list[IncidentBudgetRule]

    def validate(self, item: IncidentBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_budget_validator() -> IncidentBudgetValidator:
    return IncidentBudgetValidator(
        rules=[IncidentBudgetCodePrefixRule(prefix="Q"), IncidentBudgetRequiredLabelRule(message="incident budget needs an entry"), IncidentBudgetRequiredCodeRule(message="incident budget needs a value"), IncidentBudgetCurrencyLengthRule(max_length=1000), IncidentBudgetAllowedLabelRule(allowed=[]), IncidentBudgetLabelLengthRule(max_length=16)],
    )


class IncidentBudgetStore(Protocol):
    """Keeps incident budgets by code."""

    def find(self, code: str) -> IncidentBudget | None: ...

    def save(self, item: IncidentBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentBudget]: ...


@dataclass
class MemoryIncidentBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentBudget]
    order: list[str]

    def find(self, code: str) -> IncidentBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentBudget) -> None:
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

    def list(self) -> list[IncidentBudget]:
        out: list[IncidentBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_budget_store() -> IncidentBudgetStore:
    return MemoryIncidentBudgetStore(items={}, order=[])


@dataclass
class CachedIncidentBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentBudgetStore
    entries: dict[str, IncidentBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentBudget]:
        return self.inner.list()


def new_cached_incident_budget_store(
    inner: MemoryIncidentBudgetStore,
    ttl: int,
    clock: Clock,
) -> IncidentBudgetStore:
    return CachedIncidentBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentBudgetQuery:
    """Selects incident budgets. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentBudget) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentBudget]) -> list[IncidentBudget]:
        matched: list[IncidentBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_budgets(store: IncidentBudgetStore, query: IncidentBudgetQuery) -> list[IncidentBudget]:
    return query.apply(store.list())


@dataclass
class IncidentBudgetView:
    """How screens and exports show a incident budget."""

    code: str
    label_text: str
    contact_email: str
    updated_at: str
    currency: str
    accuracy: str
    locale_text: str
    column: str
    bytes_scanned: str
    name: str
    status_label: str


def to_incident_budget_view(item: IncidentBudget) -> IncidentBudgetView:
    return IncidentBudgetView(
        code=item.code,
        label_text=truncate(item.label, 80),
        contact_email=item.contact_email,
        updated_at=str(item.updated_at),
        currency=item.currency,
        accuracy=format(item.accuracy, ".2f"),
        locale_text=truncate(item.locale, 80),
        column=item.column,
        bytes_scanned=str(item.bytes_scanned),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_incident_budget_views(items: list[IncidentBudget]) -> list[IncidentBudgetView]:
    views: list[IncidentBudgetView] = []
    for item in items:
        views.append(to_incident_budget_view(item))
    return views


def sum_incident_budget_view(view: IncidentBudgetView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_accuracy = float(view.accuracy)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_updated_at) + parsed_accuracy + float(parsed_bytes_scanned)


@dataclass
class IncidentBudgetManager:
    """Moves incident budgets through their life cycle and keeps a journal of what it did."""

    store: IncidentBudgetStore
    validator: IncidentBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentBudgetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentBudgetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_incident_budget_manager(store: IncidentBudgetStore, clock: Clock) -> IncidentBudgetManager:
    return IncidentBudgetManager(
        store=store,
        validator=default_incident_budget_validator(),
        clock=clock,
        journal=[],
    )


def normalize_incident_budget_code(code: str) -> str:
    """Puts a incident budget code in its canonical IB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IB-"):
        return clean
    return f"IB-{clean.replace(' ', '-')}"


def incident_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_incident_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def incident_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_expectation_entries_for_budget(items: list[ExpectationEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_incident_budgets_from_entry(items: list[ExpectationEntry]) -> list[IncidentBudget]:
    out: list[IncidentBudget] = []
    for item in items:
        derived = new_incident_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_incident_budget(item: IncidentBudget) -> str:
    return expectation_tier_bucket(item.net_load())
