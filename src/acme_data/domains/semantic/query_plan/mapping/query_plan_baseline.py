"""Query plan baselines: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.exception.dimension_schedule import (
    DimensionSchedule,
    normalize_dimension_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanBaselineStatus(StrEnum):
    """Where a query plan baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanBaseline:
    """A query plan baseline. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    dataset_id: str
    amount: float
    margin: float
    ends_at: int
    notes: str
    locale: str
    weight: float
    capacity: int
    status: QueryPlanBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanBaselineStatus) -> bool:
        match self.status:
            case QueryPlanBaselineStatus.REQUESTED:
                match next_:
                    case QueryPlanBaselineStatus.REVOKED | QueryPlanBaselineStatus.EXPIRED:
                        return True
                return False
            case QueryPlanBaselineStatus.GRANTED:
                match next_:
                    case QueryPlanBaselineStatus.REVOKED | QueryPlanBaselineStatus.EXPIRED:
                        return True
                return False
            case QueryPlanBaselineStatus.REVOKED:
                return next_ == QueryPlanBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: QueryPlanBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.capacity) + self.margin, 2)

    def copy(self) -> QueryPlanBaseline:
        return QueryPlanBaseline(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            amount=self.amount,
            margin=self.margin,
            ends_at=self.ends_at,
            notes=self.notes,
            locale=self.locale,
            weight=self.weight,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_query_plan_baseline(code: str, name: str) -> QueryPlanBaseline:
    """Starts a query plan baseline in status requested."""
    return QueryPlanBaseline(
        code=code,
        name=name,
        updated_at=0,
        dataset_id="",
        amount=0.0,
        margin=0.0,
        ends_at=0,
        notes="",
        locale="",
        weight=0.0,
        capacity=0,
        status=QueryPlanBaselineStatus.REQUESTED,
    )


class QueryPlanBaselineRule(Protocol):
    """A rule a query plan baseline must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanBaseline) -> list[str]: ...


@dataclass
class QueryPlanBaselineAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: QueryPlanBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is inconsistent"]
        return []


@dataclass
class QueryPlanBaselineMarginRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanBaseline) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanBaselineUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanBaseline) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanBaselineRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanBaselineValidator:
    """Runs every rule of a query plan baseline."""

    rules: list[QueryPlanBaselineRule]

    def validate(self, item: QueryPlanBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_baseline_validator() -> QueryPlanBaselineValidator:
    return QueryPlanBaselineValidator(
        rules=[QueryPlanBaselineAllowedLocaleRule(allowed=["pending", "manual"]), QueryPlanBaselineMarginRangeRule(min=8.2, max=509.7), QueryPlanBaselineUpdatedAtRangeRule(min=120, max=86400), QueryPlanBaselineRequiredCodeRule(message="query plan baseline needs this field")],
    )


class QueryPlanBaselineStore(Protocol):
    """Keeps query plan baselines by code."""

    def find(self, code: str) -> QueryPlanBaseline | None: ...

    def save(self, item: QueryPlanBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanBaseline]: ...


@dataclass
class MemoryQueryPlanBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanBaseline]
    order: list[str]

    def find(self, code: str) -> QueryPlanBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanBaseline) -> None:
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

    def list(self) -> list[QueryPlanBaseline]:
        out: list[QueryPlanBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_baseline_store() -> QueryPlanBaselineStore:
    return MemoryQueryPlanBaselineStore(items={}, order=[])


@dataclass
class CachedQueryPlanBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanBaselineStore
    entries: dict[str, QueryPlanBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanBaseline]:
        return self.inner.list()


def new_cached_query_plan_baseline_store(
    inner: MemoryQueryPlanBaselineStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanBaselineStore:
    return CachedQueryPlanBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanBaselineQuery:
    """Selects query plan baselines. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanBaseline]) -> list[QueryPlanBaseline]:
        matched: list[QueryPlanBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_baselines(
    store: QueryPlanBaselineStore,
    query: QueryPlanBaselineQuery,
) -> list[QueryPlanBaseline]:
    return query.apply(store.list())


@dataclass
class QueryPlanBaselineView:
    """How screens and exports show a query plan baseline."""

    code: str
    name_text: str
    updated_at: str
    dataset_id: str
    amount: str
    margin: str
    ends_at: str
    notes: str
    locale: str
    weight: str
    capacity: str
    status_label: str


def to_query_plan_baseline_view(item: QueryPlanBaseline) -> QueryPlanBaselineView:
    return QueryPlanBaselineView(
        code=truncate(item.code, 80),
        name_text=item.name,
        updated_at=str(item.updated_at),
        dataset_id=item.dataset_id,
        amount=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        ends_at=str(item.ends_at),
        notes=item.notes,
        locale=truncate(item.locale, 40),
        weight=format(item.weight, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_baseline_views(items: list[QueryPlanBaseline]) -> list[QueryPlanBaselineView]:
    views: list[QueryPlanBaselineView] = []
    for item in items:
        views.append(to_query_plan_baseline_view(item))
    return views


def sum_query_plan_baseline_view(view: QueryPlanBaselineView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin)
    return float(parsed_updated_at) + parsed_amount + parsed_margin


@dataclass
class QueryPlanBaselineReport:
    """Totals of query plan baselines by locale."""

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


def build_query_plan_baseline_report(
    title: str,
    items: list[QueryPlanBaseline],
    clock: Clock,
) -> QueryPlanBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanBaselineCoordinator:
    """Moves query plan baselines through their life cycle and keeps a journal of what it did."""

    store: QueryPlanBaselineStore
    validator: QueryPlanBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_query_plan_baseline_coordinator(
    store: QueryPlanBaselineStore,
    clock: Clock,
) -> QueryPlanBaselineCoordinator:
    return QueryPlanBaselineCoordinator(
        store=store,
        validator=default_query_plan_baseline_validator(),
        clock=clock,
        journal=[],
    )


def merge_query_plan_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_plan_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_dimension_schedules_for_baseline(items: list[DimensionSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_query_plan_baselines_from_schedule(items: list[DimensionSchedule]) -> list[QueryPlanBaseline]:
    out: list[QueryPlanBaseline] = []
    for item in items:
        derived = new_query_plan_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_query_plan_baseline(item: QueryPlanBaseline) -> str:
    return normalize_dimension_schedule_code(item.code)
