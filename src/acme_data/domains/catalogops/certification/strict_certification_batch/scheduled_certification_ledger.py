"""Scheduled certification ledgers: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCertificationLedgerStatus(StrEnum):
    """Where a scheduled certification ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCertificationLedger:
    """One scheduled certification ledger, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    external_ref: str
    unit: str
    timezone: str
    score: float
    status: ScheduledCertificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationLedgerStatus) -> bool:
        match self.status:
            case ScheduledCertificationLedgerStatus.OPEN:
                return next_ == ScheduledCertificationLedgerStatus.IN_REVIEW or next_ == ScheduledCertificationLedgerStatus.ARCHIVED
            case ScheduledCertificationLedgerStatus.IN_REVIEW:
                return next_ == ScheduledCertificationLedgerStatus.REOPENED
            case ScheduledCertificationLedgerStatus.RESOLVED:
                match next_:
                    case ScheduledCertificationLedgerStatus.REOPENED | ScheduledCertificationLedgerStatus.ARCHIVED:
                        return True
                return False
            case ScheduledCertificationLedgerStatus.REOPENED:
                return next_ == ScheduledCertificationLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledCertificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ScheduledCertificationLedger:
        return ScheduledCertificationLedger(
            code=self.code,
            label=self.label,
            column=self.column,
            external_ref=self.external_ref,
            unit=self.unit,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_certification_ledger(code: str, label: str) -> ScheduledCertificationLedger:
    """Starts a scheduled certification ledger in status open."""
    return ScheduledCertificationLedger(
        code=code,
        label=label,
        column="",
        external_ref="",
        unit="",
        timezone="",
        score=0.0,
        status=ScheduledCertificationLedgerStatus.OPEN,
    )


class ScheduledCertificationLedgerRule(Protocol):
    """A rule a scheduled certification ledger must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCertificationLedger) -> list[str]: ...


@dataclass
class ScheduledCertificationLedgerRequiredColumnRule:
    message: str

    def check(self, item: ScheduledCertificationLedger) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationLedgerRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCertificationLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationLedgerCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationLedgerRequiredExternalRefRule:
    message: str

    def check(self, item: ScheduledCertificationLedger) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationLedgerLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledCertificationLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCertificationLedgerValidator:
    """Runs every rule of a scheduled certification ledger."""

    rules: list[ScheduledCertificationLedgerRule]

    def validate(self, item: ScheduledCertificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCertificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCertificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_certification_ledger_validator() -> ScheduledCertificationLedgerValidator:
    return ScheduledCertificationLedgerValidator(
        rules=[ScheduledCertificationLedgerRequiredColumnRule(message="scheduled certification ledger needs an entry"), ScheduledCertificationLedgerRequiredCodeRule(message="scheduled certification ledger needs an entry"), ScheduledCertificationLedgerCodeLengthRule(max_length=120), ScheduledCertificationLedgerRequiredExternalRefRule(message="scheduled certification ledger needs an entry"), ScheduledCertificationLedgerLabelLengthRule(max_length=16)],
    )


class ScheduledCertificationLedgerStore(Protocol):
    """Keeps scheduled certification ledgers by code."""

    def find(self, code: str) -> ScheduledCertificationLedger | None: ...

    def save(self, item: ScheduledCertificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCertificationLedger]: ...


@dataclass
class MemoryScheduledCertificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCertificationLedger]
    order: list[str]

    def find(self, code: str) -> ScheduledCertificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCertificationLedger) -> None:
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

    def list(self) -> list[ScheduledCertificationLedger]:
        out: list[ScheduledCertificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_certification_ledger_store() -> ScheduledCertificationLedgerStore:
    return MemoryScheduledCertificationLedgerStore(items={}, order=[])


@dataclass
class CachedScheduledCertificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCertificationLedgerStore
    entries: dict[str, ScheduledCertificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCertificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCertificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCertificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCertificationLedger]:
        return self.inner.list()


def new_cached_scheduled_certification_ledger_store(
    inner: MemoryScheduledCertificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCertificationLedgerStore:
    return CachedScheduledCertificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCertificationLedgerQuery:
    """Selects scheduled certification ledgers. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCertificationLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCertificationLedger]) -> list[ScheduledCertificationLedger]:
        matched: list[ScheduledCertificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_certification_ledgers(
    store: ScheduledCertificationLedgerStore,
    query: ScheduledCertificationLedgerQuery,
) -> list[ScheduledCertificationLedger]:
    return query.apply(store.list())


@dataclass
class ScheduledCertificationLedgerView:
    """How screens and exports show a scheduled certification ledger."""

    code_text: str
    label: str
    column_text: str
    external_ref: str
    unit: str
    timezone: str
    score: str
    status_label: str


def to_scheduled_certification_ledger_view(item: ScheduledCertificationLedger) -> ScheduledCertificationLedgerView:
    return ScheduledCertificationLedgerView(
        code_text=item.code,
        label=truncate(item.label, 80),
        column_text=item.column,
        external_ref=item.external_ref,
        unit=item.unit,
        timezone=item.timezone,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_certification_ledger_views(
    items: list[ScheduledCertificationLedger],
) -> list[ScheduledCertificationLedgerView]:
    views: list[ScheduledCertificationLedgerView] = []
    for item in items:
        views.append(to_scheduled_certification_ledger_view(item))
    return views


def sum_scheduled_certification_ledger_view(view: ScheduledCertificationLedgerView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class ScheduledCertificationLedgerReport:
    """Totals of scheduled certification ledgers by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_scheduled_certification_ledger_report(
    title: str,
    items: list[ScheduledCertificationLedger],
    clock: Clock,
) -> ScheduledCertificationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCertificationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCertificationLedgerManager:
    """Moves scheduled certification ledgers through their life cycle and keeps a journal of what it did."""

    store: ScheduledCertificationLedgerStore
    validator: ScheduledCertificationLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCertificationLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled certification ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCertificationLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_scheduled_certification_ledger_manager(
    store: ScheduledCertificationLedgerStore,
    clock: Clock,
) -> ScheduledCertificationLedgerManager:
    return ScheduledCertificationLedgerManager(
        store=store,
        validator=default_scheduled_certification_ledger_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_certification_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63986.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63986.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_certification_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
