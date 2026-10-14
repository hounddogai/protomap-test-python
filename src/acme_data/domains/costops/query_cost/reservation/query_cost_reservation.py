"""Query cost reservations: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.entry.batched_warehouse_credit_entry import (
    normalize_batched_warehouse_credit_entry_code,
)
from acme_data.domains.costops.warehouse_credit.entry.warehouse_credit_score import WarehouseCreditScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostReservationStatus(StrEnum):
    """Where a query cost reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostReservation:
    """A query cost reservation. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    country: str
    sequence: int
    feature_name: str
    status: QueryCostReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostReservationStatus) -> bool:
        match self.status:
            case QueryCostReservationStatus.OPEN:
                match next_:
                    case QueryCostReservationStatus.IN_REVIEW:
                        return True
                return False
            case QueryCostReservationStatus.IN_REVIEW:
                return next_ == QueryCostReservationStatus.REOPENED
            case QueryCostReservationStatus.RESOLVED:
                return next_ == QueryCostReservationStatus.REOPENED
            case QueryCostReservationStatus.REOPENED:
                return next_ == QueryCostReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: QueryCostReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) + float(self.batch_size), 2)

    def copy(self) -> QueryCostReservation:
        return QueryCostReservation(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            country=self.country,
            sequence=self.sequence,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_query_cost_reservation(code: str, name: str) -> QueryCostReservation:
    """Starts a query cost reservation in status open."""
    return QueryCostReservation(
        code=code,
        name=name,
        batch_size=0,
        country="",
        sequence=0,
        feature_name="",
        status=QueryCostReservationStatus.OPEN,
    )


class QueryCostReservationRule(Protocol):
    """A rule a query cost reservation must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostReservation) -> list[str]: ...


@dataclass
class QueryCostReservationRequiredFeatureNameRule:
    message: str

    def check(self, item: QueryCostReservation) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostReservationRequiredNameRule:
    message: str

    def check(self, item: QueryCostReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostReservationCountryLengthRule:
    max_length: int

    def check(self, item: QueryCostReservation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostReservationValidator:
    """Runs every rule of a query cost reservation."""

    rules: list[QueryCostReservationRule]

    def validate(self, item: QueryCostReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_reservation_validator() -> QueryCostReservationValidator:
    return QueryCostReservationValidator(
        rules=[QueryCostReservationRequiredFeatureNameRule(message="query cost reservation needs an entry"), QueryCostReservationRequiredNameRule(message="query cost reservation needs an entry"), QueryCostReservationCountryLengthRule(max_length=255)],
    )


class QueryCostReservationStore(Protocol):
    """Keeps query cost reservations by code."""

    def find(self, code: str) -> QueryCostReservation | None: ...

    def save(self, item: QueryCostReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostReservation]: ...


@dataclass
class MemoryQueryCostReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostReservation]
    order: list[str]

    def find(self, code: str) -> QueryCostReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostReservation) -> None:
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

    def list(self) -> list[QueryCostReservation]:
        out: list[QueryCostReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_reservation_store() -> QueryCostReservationStore:
    return MemoryQueryCostReservationStore(items={}, order=[])


@dataclass
class CachedQueryCostReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostReservationStore
    entries: dict[str, QueryCostReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostReservation]:
        return self.inner.list()


def new_cached_query_cost_reservation_store(
    inner: MemoryQueryCostReservationStore,
    ttl: int,
    clock: Clock,
) -> QueryCostReservationStore:
    return CachedQueryCostReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostReservationQuery:
    """Selects query cost reservations. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostReservation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostReservation]) -> list[QueryCostReservation]:
        matched: list[QueryCostReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_reservations(
    store: QueryCostReservationStore,
    query: QueryCostReservationQuery,
) -> list[QueryCostReservation]:
    return query.apply(store.list())


@dataclass
class QueryCostReservationView:
    """How screens and exports show a query cost reservation."""

    code: str
    name: str
    batch_size: str
    country: str
    sequence: str
    feature_name: str
    status_label: str


def to_query_cost_reservation_view(item: QueryCostReservation) -> QueryCostReservationView:
    return QueryCostReservationView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        country=truncate(item.country, 80),
        sequence=str(item.sequence),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_reservation_views(items: list[QueryCostReservation]) -> list[QueryCostReservationView]:
    views: list[QueryCostReservationView] = []
    for item in items:
        views.append(to_query_cost_reservation_view(item))
    return views


def sum_query_cost_reservation_view(view: QueryCostReservationView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_sequence = int(view.sequence)
    return float(parsed_batch_size) + float(parsed_sequence)


@dataclass
class QueryCostReservationReport:
    """Totals of query cost reservations by country."""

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


def build_query_cost_reservation_report(
    title: str,
    items: list[QueryCostReservation],
    clock: Clock,
) -> QueryCostReservationReport:
    groups: dict[str, list[QueryCostReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return QueryCostReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostReservationDesk:
    """Moves query cost reservations through their life cycle and keeps a journal of what it did."""

    store: QueryCostReservationStore
    validator: QueryCostReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_query_cost_reservation_desk(store: QueryCostReservationStore, clock: Clock) -> QueryCostReservationDesk:
    return QueryCostReservationDesk(
        store=store,
        validator=default_query_cost_reservation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_query_cost_reservation_code(code: str) -> str:
    """Puts a query cost reservation code in its canonical QCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCR-"):
        return clean
    return f"QCR-{clean.replace(' ', '-')}"


def query_cost_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20019.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20019.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_warehouse_credit_scores_for_reservation(items: list[WarehouseCreditScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_query_cost_reservations_from_score(items: list[WarehouseCreditScore]) -> list[QueryCostReservation]:
    out: list[QueryCostReservation] = []
    for item in items:
        derived = new_query_cost_reservation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_query_cost_reservation(item: QueryCostReservation) -> str:
    return normalize_batched_warehouse_credit_entry_code(item.code)
