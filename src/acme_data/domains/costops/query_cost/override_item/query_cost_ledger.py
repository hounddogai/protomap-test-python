"""Query cost ledgers: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostLedgerStatus(StrEnum):
    """Where a query cost ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryCostLedger:
    """A query cost ledger. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    dataset_id: str
    row_count: int
    sequence: int
    attributes: dict[str, str]
    status: QueryCostLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryCostLedgerStatus) -> bool:
        match self.status:
            case QueryCostLedgerStatus.PROPOSED:
                match next_:
                    case QueryCostLedgerStatus.REJECTED | QueryCostLedgerStatus.WITHDRAWN:
                        return True
                return False
            case QueryCostLedgerStatus.APPROVED:
                return next_ == QueryCostLedgerStatus.REJECTED or next_ == QueryCostLedgerStatus.WITHDRAWN
            case QueryCostLedgerStatus.REJECTED:
                return next_ == QueryCostLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: QueryCostLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.row_count), 2)

    def copy(self) -> QueryCostLedger:
        return QueryCostLedger(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            sequence=self.sequence,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_ledger(code: str, title: str) -> QueryCostLedger:
    """Starts a query cost ledger in status proposed."""
    return QueryCostLedger(
        code=code,
        title=title,
        bytes_scanned=0,
        dataset_id="",
        row_count=0,
        sequence=0,
        attributes={},
        status=QueryCostLedgerStatus.PROPOSED,
    )


class QueryCostLedgerRule(Protocol):
    """A rule a query cost ledger must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostLedger) -> list[str]: ...


@dataclass
class QueryCostLedgerRowCountRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostLedger) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class QueryCostLedgerCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostLedgerRequiredTitleRule:
    message: str

    def check(self, item: QueryCostLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryCostLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class QueryCostLedgerRequiredCodeRule:
    message: str

    def check(self, item: QueryCostLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostLedgerSequenceRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostLedger) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class QueryCostLedgerValidator:
    """Runs every rule of a query cost ledger."""

    rules: list[QueryCostLedgerRule]

    def validate(self, item: QueryCostLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_ledger_validator() -> QueryCostLedgerValidator:
    return QueryCostLedgerValidator(
        rules=[QueryCostLedgerRowCountRangeRule(min=16, max=64), QueryCostLedgerCodeLengthRule(max_length=1000), QueryCostLedgerRequiredTitleRule(message="query cost ledger needs this field"), QueryCostLedgerAllowedCodeRule(allowed=["legacy"]), QueryCostLedgerRequiredCodeRule(message="query cost ledger needs this field"), QueryCostLedgerSequenceRangeRule(min=32, max=3600)],
    )


class QueryCostLedgerStore(Protocol):
    """Keeps query cost ledgers by code."""

    def find(self, code: str) -> QueryCostLedger | None: ...

    def save(self, item: QueryCostLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostLedger]: ...


@dataclass
class MemoryQueryCostLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostLedger]
    order: list[str]

    def find(self, code: str) -> QueryCostLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostLedger) -> None:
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

    def list(self) -> list[QueryCostLedger]:
        out: list[QueryCostLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_ledger_store() -> QueryCostLedgerStore:
    return MemoryQueryCostLedgerStore(items={}, order=[])


@dataclass
class CachedQueryCostLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostLedgerStore
    entries: dict[str, QueryCostLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostLedger]:
        return self.inner.list()


def new_cached_query_cost_ledger_store(
    inner: MemoryQueryCostLedgerStore,
    ttl: int,
    clock: Clock,
) -> QueryCostLedgerStore:
    return CachedQueryCostLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostLedgerQuery:
    """Selects query cost ledgers. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostLedger]) -> list[QueryCostLedger]:
        matched: list[QueryCostLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_ledgers(store: QueryCostLedgerStore, query: QueryCostLedgerQuery) -> list[QueryCostLedger]:
    return query.apply(store.list())


@dataclass
class QueryCostLedgerReport:
    """Totals of query cost ledgers by title."""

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


def build_query_cost_ledger_report(title: str, items: list[QueryCostLedger], clock: Clock) -> QueryCostLedgerReport:
    groups: dict[str, list[QueryCostLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return QueryCostLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostLedgerDesk:
    """Moves query cost ledgers through their life cycle and keeps a journal of what it did."""

    store: QueryCostLedgerStore
    validator: QueryCostLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostLedgerStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostLedgerStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_query_cost_ledger_desk(store: QueryCostLedgerStore, clock: Clock) -> QueryCostLedgerDesk:
    return QueryCostLedgerDesk(
        store=store,
        validator=default_query_cost_ledger_validator(),
        clock=clock,
        journal=[],
    )


def classify_query_cost_ledger(score: float) -> str:
    """Names the band a query cost ledger score falls in."""
    if score < 60.9:
        return "watch"
    if score < 80.8:
        return "medium"
    return "elevated"


def query_cost_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
