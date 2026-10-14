"""Budget records: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetRecordStatus(StrEnum):
    """Where a budget record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetRecord:
    """A budget record. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    ends_at: int
    score: float
    category: str
    null_ratio: float
    quantity: int
    accuracy: float
    amount: float
    cost: float
    status: BudgetRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetRecordStatus) -> bool:
        match self.status:
            case BudgetRecordStatus.NEW:
                match next_:
                    case BudgetRecordStatus.QUEUED | BudgetRecordStatus.DONE:
                        return True
                return False
            case BudgetRecordStatus.QUEUED:
                match next_:
                    case BudgetRecordStatus.FAILED:
                        return True
                return False
            case BudgetRecordStatus.RUNNING:
                match next_:
                    case BudgetRecordStatus.FAILED:
                        return True
                return False
            case BudgetRecordStatus.DONE:
                return next_ == BudgetRecordStatus.FAILED
        return False

    def move_to(self, next_: BudgetRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.accuracy + float(self.quantity), 2)

    def copy(self) -> BudgetRecord:
        return BudgetRecord(
            code=self.code,
            name=self.name,
            active=self.active,
            ends_at=self.ends_at,
            score=self.score,
            category=self.category,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            accuracy=self.accuracy,
            amount=self.amount,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_budget_record(code: str, name: str) -> BudgetRecord:
    """Starts a budget record in status new."""
    return BudgetRecord(
        code=code,
        name=name,
        active=False,
        ends_at=0,
        score=0.0,
        category="",
        null_ratio=0.0,
        quantity=0,
        accuracy=0.0,
        amount=0.0,
        cost=0.0,
        status=BudgetRecordStatus.NEW,
    )


class BudgetRecordRule(Protocol):
    """A rule a budget record must pass. Check returns its problems, or none."""

    def check(self, item: BudgetRecord) -> list[str]: ...


@dataclass
class BudgetRecordCodePrefixRule:
    prefix: str

    def check(self, item: BudgetRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetRecordCategoryLengthRule:
    max_length: int

    def check(self, item: BudgetRecord) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetRecordCodeLengthRule:
    max_length: int

    def check(self, item: BudgetRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetRecordRequiredNameRule:
    message: str

    def check(self, item: BudgetRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetRecordEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: BudgetRecord) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BudgetRecordValidator:
    """Runs every rule of a budget record."""

    rules: list[BudgetRecordRule]

    def validate(self, item: BudgetRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_record_validator() -> BudgetRecordValidator:
    return BudgetRecordValidator(
        rules=[BudgetRecordCodePrefixRule(prefix="REF"), BudgetRecordCategoryLengthRule(max_length=255), BudgetRecordCodeLengthRule(max_length=86400), BudgetRecordRequiredNameRule(message="budget record needs a value"), BudgetRecordEndsAtRangeRule(min=255, max=3600)],
    )


class BudgetRecordStore(Protocol):
    """Keeps budget records by code."""

    def find(self, code: str) -> BudgetRecord | None: ...

    def save(self, item: BudgetRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetRecord]: ...


@dataclass
class MemoryBudgetRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetRecord]
    order: list[str]

    def find(self, code: str) -> BudgetRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetRecord) -> None:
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

    def list(self) -> list[BudgetRecord]:
        out: list[BudgetRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_record_store() -> BudgetRecordStore:
    return MemoryBudgetRecordStore(items={}, order=[])


@dataclass
class CachedBudgetRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetRecordStore
    entries: dict[str, BudgetRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetRecord]:
        return self.inner.list()


def new_cached_budget_record_store(inner: MemoryBudgetRecordStore, ttl: int, clock: Clock) -> BudgetRecordStore:
    return CachedBudgetRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetRecordQuery:
    """Selects budget records. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetRecord]) -> list[BudgetRecord]:
        matched: list[BudgetRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_records(store: BudgetRecordStore, query: BudgetRecordQuery) -> list[BudgetRecord]:
    return query.apply(store.list())


@dataclass
class BudgetRecordView:
    """How screens and exports show a budget record."""

    code: str
    name: str
    active: str
    ends_at: str
    score_text: str
    category: str
    null_ratio: str
    quantity_text: str
    accuracy: str
    amount: str
    cost: str
    status_label: str


def to_budget_record_view(item: BudgetRecord) -> BudgetRecordView:
    return BudgetRecordView(
        code=item.code,
        name=item.name,
        active=f"{item.active}",
        ends_at=str(item.ends_at),
        score_text=format(item.score, ".2f"),
        category=truncate(item.category, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        quantity_text=str(item.quantity),
        accuracy=format(item.accuracy, ".2f"),
        amount=format(item.amount, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_record_views(items: list[BudgetRecord]) -> list[BudgetRecordView]:
    views: list[BudgetRecordView] = []
    for item in items:
        views.append(to_budget_record_view(item))
    return views


def sum_budget_record_view(view: BudgetRecordView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_score = float(view.score_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_ends_at) + parsed_score + parsed_null_ratio


@dataclass
class BudgetRecordReport:
    """Totals of budget records by category."""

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


def build_budget_record_report(title: str, items: list[BudgetRecord], clock: Clock) -> BudgetRecordReport:
    groups: dict[str, list[BudgetRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return BudgetRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BudgetRecordCoordinator:
    """Moves budget records through their life cycle and keeps a journal of what it did."""

    store: BudgetRecordStore
    validator: BudgetRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget record {code} not found")
        self.validator.require_valid(item)
        item.move_to(BudgetRecordStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"budget record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BudgetRecordStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_budget_record_coordinator(store: BudgetRecordStore, clock: Clock) -> BudgetRecordCoordinator:
    return BudgetRecordCoordinator(
        store=store,
        validator=default_budget_record_validator(),
        clock=clock,
        journal=[],
    )


def budget_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_budget_record(score: float) -> str:
    """Names the band a budget record score falls in."""
    if score < 8.2:
        return "minimal"
    if score < 24.3:
        return "critical"
    if score < 91.7:
        return "medium"
    if score < 97.3:
        return "elevated"
    return "low"


def budget_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
