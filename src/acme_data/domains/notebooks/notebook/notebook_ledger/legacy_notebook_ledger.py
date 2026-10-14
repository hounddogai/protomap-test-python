"""Legacy notebook ledgers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyNotebookLedgerStatus(StrEnum):
    """Where a legacy notebook ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyNotebookLedger:
    """The record of a legacy notebook ledger and its current status."""

    code: str
    label: str
    archived: bool
    category: str
    job_id: str
    retries: int
    quantity: int
    status: LegacyNotebookLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyNotebookLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyNotebookLedgerStatus) -> bool:
        match self.status:
            case LegacyNotebookLedgerStatus.DRAFT:
                return next_ == LegacyNotebookLedgerStatus.SUSPENDED
            case LegacyNotebookLedgerStatus.PENDING:
                match next_:
                    case LegacyNotebookLedgerStatus.ACTIVE:
                        return True
                return False
            case LegacyNotebookLedgerStatus.ACTIVE:
                return next_ == LegacyNotebookLedgerStatus.SUSPENDED or next_ == LegacyNotebookLedgerStatus.CLOSED
            case LegacyNotebookLedgerStatus.SUSPENDED:
                return next_ == LegacyNotebookLedgerStatus.CLOSED
        return False

    def move_to(self, next_: LegacyNotebookLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy notebook ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * float(self.retries), 2)

    def copy(self) -> LegacyNotebookLedger:
        return LegacyNotebookLedger(
            code=self.code,
            label=self.label,
            archived=self.archived,
            category=self.category,
            job_id=self.job_id,
            retries=self.retries,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_notebook_ledger(code: str, label: str) -> LegacyNotebookLedger:
    """Starts a legacy notebook ledger in status draft."""
    return LegacyNotebookLedger(
        code=code,
        label=label,
        archived=False,
        category="",
        job_id="",
        retries=0,
        quantity=0,
        status=LegacyNotebookLedgerStatus.DRAFT,
    )


class LegacyNotebookLedgerRule(Protocol):
    """A rule a legacy notebook ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyNotebookLedger) -> list[str]: ...


@dataclass
class LegacyNotebookLedgerCodePrefixRule:
    prefix: str

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyNotebookLedgerQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyNotebookLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyNotebookLedgerAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is not allowed"]
        return []


@dataclass
class LegacyNotebookLedgerLabelLengthRule:
    max_length: int

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyNotebookLedgerRequiredLabelRule:
    message: str

    def check(self, item: LegacyNotebookLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyNotebookLedgerValidator:
    """Runs every rule of a legacy notebook ledger."""

    rules: list[LegacyNotebookLedgerRule]

    def validate(self, item: LegacyNotebookLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyNotebookLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyNotebookLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_notebook_ledger_validator() -> LegacyNotebookLedgerValidator:
    return LegacyNotebookLedgerValidator(
        rules=[LegacyNotebookLedgerCodePrefixRule(prefix="OPS"), LegacyNotebookLedgerQuantityRangeRule(min=120, max=86400), LegacyNotebookLedgerJobIdLengthRule(max_length=86400), LegacyNotebookLedgerAllowedCategoryRule(allowed=["pending", "lenient", "adaptive"]), LegacyNotebookLedgerLabelLengthRule(max_length=86400), LegacyNotebookLedgerRequiredLabelRule(message="legacy notebook ledger needs an entry")],
    )


class LegacyNotebookLedgerStore(Protocol):
    """Keeps legacy notebook ledgers by code."""

    def find(self, code: str) -> LegacyNotebookLedger | None: ...

    def save(self, item: LegacyNotebookLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyNotebookLedger]: ...


@dataclass
class MemoryLegacyNotebookLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyNotebookLedger]
    order: list[str]

    def find(self, code: str) -> LegacyNotebookLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyNotebookLedger) -> None:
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

    def list(self) -> list[LegacyNotebookLedger]:
        out: list[LegacyNotebookLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_notebook_ledger_store() -> LegacyNotebookLedgerStore:
    return MemoryLegacyNotebookLedgerStore(items={}, order=[])


@dataclass
class CachedLegacyNotebookLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyNotebookLedgerStore
    entries: dict[str, LegacyNotebookLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyNotebookLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyNotebookLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyNotebookLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyNotebookLedger]:
        return self.inner.list()


def new_cached_legacy_notebook_ledger_store(
    inner: MemoryLegacyNotebookLedgerStore,
    ttl: int,
    clock: Clock,
) -> LegacyNotebookLedgerStore:
    return CachedLegacyNotebookLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyNotebookLedgerQuery:
    """Selects legacy notebook ledgers. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyNotebookLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyNotebookLedger]) -> list[LegacyNotebookLedger]:
        matched: list[LegacyNotebookLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_notebook_ledgers(
    store: LegacyNotebookLedgerStore,
    query: LegacyNotebookLedgerQuery,
) -> list[LegacyNotebookLedger]:
    return query.apply(store.list())


@dataclass
class LegacyNotebookLedgerView:
    """How screens and exports show a legacy notebook ledger."""

    code_text: str
    label: str
    archived: str
    category: str
    job_id: str
    retries_text: str
    quantity: str
    status_label: str


def to_legacy_notebook_ledger_view(item: LegacyNotebookLedger) -> LegacyNotebookLedgerView:
    return LegacyNotebookLedgerView(
        code_text=item.code,
        label=item.label,
        archived=f"{item.archived}",
        category=item.category,
        job_id=item.job_id,
        retries_text=str(item.retries),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_notebook_ledger_views(items: list[LegacyNotebookLedger]) -> list[LegacyNotebookLedgerView]:
    views: list[LegacyNotebookLedgerView] = []
    for item in items:
        views.append(to_legacy_notebook_ledger_view(item))
    return views


def sum_legacy_notebook_ledger_view(view: LegacyNotebookLedgerView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_retries) + float(parsed_quantity)


@dataclass
class LegacyNotebookLedgerReport:
    """Totals of legacy notebook ledgers by category."""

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


def build_legacy_notebook_ledger_report(
    title: str,
    items: list[LegacyNotebookLedger],
    clock: Clock,
) -> LegacyNotebookLedgerReport:
    groups: dict[str, list[LegacyNotebookLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyNotebookLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LegacyNotebookLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyNotebookLedgerManager:
    """Moves legacy notebook ledgers through their life cycle and keeps a journal of what it did."""

    store: LegacyNotebookLedgerStore
    validator: LegacyNotebookLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy notebook ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyNotebookLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy notebook ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyNotebookLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_notebook_ledger_manager(
    store: LegacyNotebookLedgerStore,
    clock: Clock,
) -> LegacyNotebookLedgerManager:
    return LegacyNotebookLedgerManager(
        store=store,
        validator=default_legacy_notebook_ledger_validator(),
        clock=clock,
        journal=[],
    )


def legacy_notebook_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_legacy_notebook_ledger_code(code: str) -> str:
    """Puts a legacy notebook ledger code in its canonical LNL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LNL-"):
        return clean
    return f"LNL-{clean.replace(' ', '-')}"
