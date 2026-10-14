"""Purpose ledgers: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_request.manual_audit_request import manual_audit_request_weight
from acme_data.domains.governance.audit.audit_request.primary_audit_cycle import PrimaryAuditCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeLedgerStatus(StrEnum):
    """Where a purpose ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeLedger:
    """A purpose ledger as the purpose team keeps it."""

    code: str
    label: str
    maximum: float
    sample_rate: float
    timezone: str
    attributes: dict[str, str]
    country: str
    category: str
    ends_at: int
    status: PurposeLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeLedgerStatus) -> bool:
        match self.status:
            case PurposeLedgerStatus.OPEN:
                match next_:
                    case PurposeLedgerStatus.ARCHIVED:
                        return True
                return False
            case PurposeLedgerStatus.IN_REVIEW:
                match next_:
                    case PurposeLedgerStatus.RESOLVED | PurposeLedgerStatus.ARCHIVED:
                        return True
                return False
            case PurposeLedgerStatus.RESOLVED:
                match next_:
                    case PurposeLedgerStatus.REOPENED | PurposeLedgerStatus.ARCHIVED:
                        return True
                return False
            case PurposeLedgerStatus.REOPENED:
                match next_:
                    case PurposeLedgerStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> PurposeLedger:
        return PurposeLedger(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            attributes=self.attributes,
            country=self.country,
            category=self.category,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_purpose_ledger(code: str, label: str) -> PurposeLedger:
    """Starts a purpose ledger in status open."""
    return PurposeLedger(
        code=code,
        label=label,
        maximum=0.0,
        sample_rate=0.0,
        timezone="",
        attributes={},
        country="",
        category="",
        ends_at=0,
        status=PurposeLedgerStatus.OPEN,
    )


class PurposeLedgerRule(Protocol):
    """A rule a purpose ledger must pass. Check returns its problems, or none."""

    def check(self, item: PurposeLedger) -> list[str]: ...


@dataclass
class PurposeLedgerRequiredCountryRule:
    message: str

    def check(self, item: PurposeLedger) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeLedgerLabelLengthRule:
    max_length: int

    def check(self, item: PurposeLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeLedgerMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PurposeLedger) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PurposeLedgerTimezoneLengthRule:
    max_length: int

    def check(self, item: PurposeLedger) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeLedgerValidator:
    """Runs every rule of a purpose ledger."""

    rules: list[PurposeLedgerRule]

    def validate(self, item: PurposeLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_ledger_validator() -> PurposeLedgerValidator:
    return PurposeLedgerValidator(
        rules=[PurposeLedgerRequiredCountryRule(message="purpose ledger needs this field"), PurposeLedgerLabelLengthRule(max_length=255), PurposeLedgerMaximumRangeRule(min=5.1, max=3338.4), PurposeLedgerTimezoneLengthRule(max_length=255)],
    )


class PurposeLedgerStore(Protocol):
    """Keeps purpose ledgers by code."""

    def find(self, code: str) -> PurposeLedger | None: ...

    def save(self, item: PurposeLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeLedger]: ...


@dataclass
class MemoryPurposeLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeLedger]
    order: list[str]

    def find(self, code: str) -> PurposeLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeLedger) -> None:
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

    def list(self) -> list[PurposeLedger]:
        out: list[PurposeLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_ledger_store() -> PurposeLedgerStore:
    return MemoryPurposeLedgerStore(items={}, order=[])


@dataclass
class CachedPurposeLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeLedgerStore
    entries: dict[str, PurposeLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeLedger]:
        return self.inner.list()


def new_cached_purpose_ledger_store(inner: MemoryPurposeLedgerStore, ttl: int, clock: Clock) -> PurposeLedgerStore:
    return CachedPurposeLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeLedgerQuery:
    """Selects purpose ledgers. Empty fields match all."""

    country: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeLedger]) -> list[PurposeLedger]:
        matched: list[PurposeLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_ledgers(store: PurposeLedgerStore, query: PurposeLedgerQuery) -> list[PurposeLedger]:
    return query.apply(store.list())


@dataclass
class PurposeLedgerView:
    """How screens and exports show a purpose ledger."""

    code: str
    label: str
    maximum: str
    sample_rate: str
    timezone_text: str
    country: str
    category: str
    ends_at_text: str
    status_label: str


def to_purpose_ledger_view(item: PurposeLedger) -> PurposeLedgerView:
    return PurposeLedgerView(
        code=truncate(item.code, 64),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        timezone_text=item.timezone,
        country=truncate(item.country, 80),
        category=item.category,
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_ledger_views(items: list[PurposeLedger]) -> list[PurposeLedgerView]:
    views: list[PurposeLedgerView] = []
    for item in items:
        views.append(to_purpose_ledger_view(item))
    return views


def sum_purpose_ledger_view(view: PurposeLedgerView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_maximum + parsed_sample_rate + float(parsed_ends_at)


@dataclass
class PurposeLedgerReport:
    """Totals of purpose ledgers by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_purpose_ledger_report(title: str, items: list[PurposeLedger], clock: Clock) -> PurposeLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PurposeLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PurposeLedgerManager:
    """Moves purpose ledgers through their life cycle and keeps a journal of what it did."""

    store: PurposeLedgerStore
    validator: PurposeLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_purpose_ledger_manager(store: PurposeLedgerStore, clock: Clock) -> PurposeLedgerManager:
    return PurposeLedgerManager(store=store, validator=default_purpose_ledger_validator(), clock=clock, journal=[])


def classify_purpose_ledger(score: float) -> str:
    """Names the band a purpose ledger score falls in."""
    if score < 47.3:
        return "low"
    if score < 91.1:
        return "watch"
    return "high"


def purpose_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def purpose_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_audit_cycles_for_ledger(items: list[PrimaryAuditCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_purpose_ledgers_from_cycle(items: list[PrimaryAuditCycle]) -> list[PurposeLedger]:
    out: list[PurposeLedger] = []
    for item in items:
        derived = new_purpose_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_purpose_ledger(item: PurposeLedger) -> float:
    return manual_audit_request_weight(9, True)
