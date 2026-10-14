"""Access request records: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestRecordStatus(StrEnum):
    """Where a access request record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AccessRequestRecord:
    """A access request record as the access request team keeps it."""

    code: str
    title: str
    dataset_id: str
    currency: str
    description: str
    margin: float
    budget: float
    status: AccessRequestRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestRecordStatus) -> bool:
        match self.status:
            case AccessRequestRecordStatus.DRAFT:
                match next_:
                    case AccessRequestRecordStatus.SUSPENDED:
                        return True
                return False
            case AccessRequestRecordStatus.PENDING:
                match next_:
                    case AccessRequestRecordStatus.ACTIVE | AccessRequestRecordStatus.SUSPENDED:
                        return True
                return False
            case AccessRequestRecordStatus.ACTIVE:
                return next_ == AccessRequestRecordStatus.SUSPENDED or next_ == AccessRequestRecordStatus.CLOSED
            case AccessRequestRecordStatus.SUSPENDED:
                return next_ == AccessRequestRecordStatus.CLOSED
        return False

    def move_to(self, next_: AccessRequestRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(self.budget * self.margin, 2)

    def copy(self) -> AccessRequestRecord:
        return AccessRequestRecord(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            currency=self.currency,
            description=self.description,
            margin=self.margin,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_access_request_record(code: str, title: str) -> AccessRequestRecord:
    """Starts a access request record in status draft."""
    return AccessRequestRecord(
        code=code,
        title=title,
        dataset_id="",
        currency="",
        description="",
        margin=0.0,
        budget=0.0,
        status=AccessRequestRecordStatus.DRAFT,
    )


class AccessRequestRecordRule(Protocol):
    """A rule a access request record must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestRecord) -> list[str]: ...


@dataclass
class AccessRequestRecordRequiredCurrencyRule:
    message: str

    def check(self, item: AccessRequestRecord) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestRecord) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestRecord) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AccessRequestRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AccessRequestRecordValidator:
    """Runs every rule of a access request record."""

    rules: list[AccessRequestRecordRule]

    def validate(self, item: AccessRequestRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_record_validator() -> AccessRequestRecordValidator:
    return AccessRequestRecordValidator(
        rules=[AccessRequestRecordRequiredCurrencyRule(message="access request record needs this field"), AccessRequestRecordMarginRangeRule(min=3.1, max=168.7), AccessRequestRecordBudgetRangeRule(min=1.5, max=1692.7), AccessRequestRecordAllowedCodeRule(allowed=[])],
    )


class AccessRequestRecordStore(Protocol):
    """Keeps access request records by code."""

    def find(self, code: str) -> AccessRequestRecord | None: ...

    def save(self, item: AccessRequestRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestRecord]: ...


@dataclass
class MemoryAccessRequestRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestRecord]
    order: list[str]

    def find(self, code: str) -> AccessRequestRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestRecord) -> None:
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

    def list(self) -> list[AccessRequestRecord]:
        out: list[AccessRequestRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_record_store() -> AccessRequestRecordStore:
    return MemoryAccessRequestRecordStore(items={}, order=[])


@dataclass
class CachedAccessRequestRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestRecordStore
    entries: dict[str, AccessRequestRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestRecord]:
        return self.inner.list()


def new_cached_access_request_record_store(
    inner: MemoryAccessRequestRecordStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestRecordStore:
    return CachedAccessRequestRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestRecordQuery:
    """Selects access request records. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestRecord]) -> list[AccessRequestRecord]:
        matched: list[AccessRequestRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_records(
    store: AccessRequestRecordStore,
    query: AccessRequestRecordQuery,
) -> list[AccessRequestRecord]:
    return query.apply(store.list())


@dataclass
class AccessRequestRecordView:
    """How screens and exports show a access request record."""

    code: str
    title: str
    dataset_id_text: str
    currency: str
    description: str
    margin: str
    budget_text: str
    status_label: str


def to_access_request_record_view(item: AccessRequestRecord) -> AccessRequestRecordView:
    return AccessRequestRecordView(
        code=truncate(item.code, 120),
        title=item.title,
        dataset_id_text=item.dataset_id,
        currency=truncate(item.currency, 64),
        description=truncate(item.description, 80),
        margin=format(item.margin, ".2f"),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_record_views(items: list[AccessRequestRecord]) -> list[AccessRequestRecordView]:
    views: list[AccessRequestRecordView] = []
    for item in items:
        views.append(to_access_request_record_view(item))
    return views


def sum_access_request_record_view(view: AccessRequestRecordView) -> float:
    parsed_margin = float(view.margin)
    parsed_budget = float(view.budget_text)
    return parsed_margin + parsed_budget


@dataclass
class AccessRequestRecordReport:
    """Totals of access request records by title."""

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


def build_access_request_record_report(
    title: str,
    items: list[AccessRequestRecord],
    clock: Clock,
) -> AccessRequestRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestRecordCoordinator:
    """Moves access request records through their life cycle and keeps a journal of what it did."""

    store: AccessRequestRecordStore
    validator: AccessRequestRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request record {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestRecordStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestRecordStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_access_request_record_coordinator(
    store: AccessRequestRecordStore,
    clock: Clock,
) -> AccessRequestRecordCoordinator:
    return AccessRequestRecordCoordinator(
        store=store,
        validator=default_access_request_record_validator(),
        clock=clock,
        journal=[],
    )


def access_request_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_access_request_record(score: float) -> str:
    """Names the band a access request record score falls in."""
    if score < 16.8:
        return "elevated"
    if score < 99.9:
        return "medium"
    return "watch"


def merge_access_request_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
