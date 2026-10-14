"""Legacy query cost allocations: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyQueryCostAllocationStatus(StrEnum):
    """Where a legacy query cost allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyQueryCostAllocation:
    """One legacy query cost allocation, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    locale: str
    archived: bool
    freshness_hours: int
    attempts: int
    dataset_id: str
    status: LegacyQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryCostAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryCostAllocationStatus) -> bool:
        match self.status:
            case LegacyQueryCostAllocationStatus.DRAFT:
                match next_:
                    case LegacyQueryCostAllocationStatus.ACTIVE:
                        return True
                return False
            case LegacyQueryCostAllocationStatus.PENDING:
                match next_:
                    case LegacyQueryCostAllocationStatus.SUSPENDED | LegacyQueryCostAllocationStatus.CLOSED:
                        return True
                return False
            case LegacyQueryCostAllocationStatus.ACTIVE:
                return next_ == LegacyQueryCostAllocationStatus.CLOSED
            case LegacyQueryCostAllocationStatus.SUSPENDED:
                match next_:
                    case LegacyQueryCostAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) + float(self.attempts), 2)

    def copy(self) -> LegacyQueryCostAllocation:
        return LegacyQueryCostAllocation(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            locale=self.locale,
            archived=self.archived,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_query_cost_allocation(code: str, title: str) -> LegacyQueryCostAllocation:
    """Starts a legacy query cost allocation in status draft."""
    return LegacyQueryCostAllocation(
        code=code,
        title=title,
        watermark=0,
        locale="",
        archived=False,
        freshness_hours=0,
        attempts=0,
        dataset_id="",
        status=LegacyQueryCostAllocationStatus.DRAFT,
    )


class LegacyQueryCostAllocationRule(Protocol):
    """A rule a legacy query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryCostAllocation) -> list[str]: ...


@dataclass
class LegacyQueryCostAllocationRequiredTitleRule:
    message: str

    def check(self, item: LegacyQueryCostAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostAllocationRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyQueryCostAllocation) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostAllocationFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryCostAllocation) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyQueryCostAllocationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyQueryCostAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LegacyQueryCostAllocationValidator:
    """Runs every rule of a legacy query cost allocation."""

    rules: list[LegacyQueryCostAllocationRule]

    def validate(self, item: LegacyQueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_cost_allocation_validator() -> LegacyQueryCostAllocationValidator:
    return LegacyQueryCostAllocationValidator(
        rules=[LegacyQueryCostAllocationRequiredTitleRule(message="legacy query cost allocation needs a value"), LegacyQueryCostAllocationRequiredDatasetIdRule(message="legacy query cost allocation needs an entry"), LegacyQueryCostAllocationFreshnessHoursRangeRule(min=32, max=80), LegacyQueryCostAllocationAllowedCodeRule(allowed=["batched", "strict", "lenient"])],
    )


class LegacyQueryCostAllocationStore(Protocol):
    """Keeps legacy query cost allocations by code."""

    def find(self, code: str) -> LegacyQueryCostAllocation | None: ...

    def save(self, item: LegacyQueryCostAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryCostAllocation]: ...


@dataclass
class MemoryLegacyQueryCostAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryCostAllocation]
    order: list[str]

    def find(self, code: str) -> LegacyQueryCostAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryCostAllocation) -> None:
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

    def list(self) -> list[LegacyQueryCostAllocation]:
        out: list[LegacyQueryCostAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_cost_allocation_store() -> LegacyQueryCostAllocationStore:
    return MemoryLegacyQueryCostAllocationStore(items={}, order=[])


@dataclass
class CachedLegacyQueryCostAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryCostAllocationStore
    entries: dict[str, LegacyQueryCostAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryCostAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryCostAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryCostAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryCostAllocation]:
        return self.inner.list()


def new_cached_legacy_query_cost_allocation_store(
    inner: MemoryLegacyQueryCostAllocationStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryCostAllocationStore:
    return CachedLegacyQueryCostAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryCostAllocationQuery:
    """Selects legacy query cost allocations. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryCostAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryCostAllocation]) -> list[LegacyQueryCostAllocation]:
        matched: list[LegacyQueryCostAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_cost_allocations(
    store: LegacyQueryCostAllocationStore,
    query: LegacyQueryCostAllocationQuery,
) -> list[LegacyQueryCostAllocation]:
    return query.apply(store.list())


@dataclass
class LegacyQueryCostAllocationView:
    """How screens and exports show a legacy query cost allocation."""

    code: str
    title: str
    watermark: str
    locale_text: str
    archived: str
    freshness_hours: str
    attempts_text: str
    dataset_id: str
    status_label: str


def to_legacy_query_cost_allocation_view(item: LegacyQueryCostAllocation) -> LegacyQueryCostAllocationView:
    return LegacyQueryCostAllocationView(
        code=item.code,
        title=truncate(item.title, 64),
        watermark=str(item.watermark),
        locale_text=truncate(item.locale, 120),
        archived=f"{item.archived}",
        freshness_hours=str(item.freshness_hours),
        attempts_text=str(item.attempts),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_cost_allocation_views(
    items: list[LegacyQueryCostAllocation],
) -> list[LegacyQueryCostAllocationView]:
    views: list[LegacyQueryCostAllocationView] = []
    for item in items:
        views.append(to_legacy_query_cost_allocation_view(item))
    return views


def sum_legacy_query_cost_allocation_view(view: LegacyQueryCostAllocationView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_watermark) + float(parsed_freshness_hours) + float(parsed_attempts)


@dataclass
class LegacyQueryCostAllocationReport:
    """Totals of legacy query cost allocations by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_query_cost_allocation_report(
    title: str,
    items: list[LegacyQueryCostAllocation],
    clock: Clock,
) -> LegacyQueryCostAllocationReport:
    groups: dict[str, list[LegacyQueryCostAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyQueryCostAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return LegacyQueryCostAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyQueryCostAllocationService:
    """Moves legacy query cost allocations through their life cycle and keeps a journal of what it did."""

    store: LegacyQueryCostAllocationStore
    validator: LegacyQueryCostAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQueryCostAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQueryCostAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_query_cost_allocation_service(
    store: LegacyQueryCostAllocationStore,
    clock: Clock,
) -> LegacyQueryCostAllocationService:
    return LegacyQueryCostAllocationService(
        store=store,
        validator=default_legacy_query_cost_allocation_validator(),
        clock=clock,
        journal=[],
    )


def normalize_legacy_query_cost_allocation_code(code: str) -> str:
    """Puts a legacy query cost allocation code in its canonical LQCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQCA-"):
        return clean
    return f"LQCA-{clean.replace(' ', '-')}"


def legacy_query_cost_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34117.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34117.0:
            break
        spent += amount
        accepted += 1
    return accepted
