"""Query plan bundles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanBundleStatus(StrEnum):
    """Where a query plan bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryPlanBundle:
    """A query plan bundle as the query plan team keeps it."""

    code: str
    name: str
    dataset_id: str
    limit: int
    cost: float
    starts_at: int
    region: str
    attributes: dict[str, str]
    status: QueryPlanBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanBundleStatus) -> bool:
        match self.status:
            case QueryPlanBundleStatus.DRAFT:
                match next_:
                    case QueryPlanBundleStatus.SUSPENDED | QueryPlanBundleStatus.CLOSED:
                        return True
                return False
            case QueryPlanBundleStatus.PENDING:
                return next_ == QueryPlanBundleStatus.ACTIVE or next_ == QueryPlanBundleStatus.CLOSED
            case QueryPlanBundleStatus.ACTIVE:
                return next_ == QueryPlanBundleStatus.SUSPENDED or next_ == QueryPlanBundleStatus.CLOSED
            case QueryPlanBundleStatus.SUSPENDED:
                match next_:
                    case QueryPlanBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'query plan bundle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.limit) * self.cost, 2)

    def copy(self) -> QueryPlanBundle:
        return QueryPlanBundle(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            limit=self.limit,
            cost=self.cost,
            starts_at=self.starts_at,
            region=self.region,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_plan_bundle(code: str, name: str) -> QueryPlanBundle:
    """Starts a query plan bundle in status draft."""
    return QueryPlanBundle(
        code=code,
        name=name,
        dataset_id="",
        limit=0,
        cost=0.0,
        starts_at=0,
        region="",
        attributes={},
        status=QueryPlanBundleStatus.DRAFT,
    )


class QueryPlanBundleRule(Protocol):
    """A rule a query plan bundle must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanBundle) -> list[str]: ...


@dataclass
class QueryPlanBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanBundle) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanBundleCostRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanBundle) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanBundleRequiredRegionRule:
    message: str

    def check(self, item: QueryPlanBundle) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanBundleValidator:
    """Runs every rule of a query plan bundle."""

    rules: list[QueryPlanBundleRule]

    def validate(self, item: QueryPlanBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_bundle_validator() -> QueryPlanBundleValidator:
    return QueryPlanBundleValidator(
        rules=[QueryPlanBundleStartsAtRangeRule(min=16, max=16), QueryPlanBundleCostRangeRule(min=5.1, max=2995.9), QueryPlanBundleRequiredRegionRule(message="query plan bundle needs this field")],
    )


class QueryPlanBundleStore(Protocol):
    """Keeps query plan bundles by code."""

    def find(self, code: str) -> QueryPlanBundle | None: ...

    def save(self, item: QueryPlanBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanBundle]: ...


@dataclass
class MemoryQueryPlanBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanBundle]
    order: list[str]

    def find(self, code: str) -> QueryPlanBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanBundle) -> None:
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

    def list(self) -> list[QueryPlanBundle]:
        out: list[QueryPlanBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_bundle_store() -> QueryPlanBundleStore:
    return MemoryQueryPlanBundleStore(items={}, order=[])


@dataclass
class CachedQueryPlanBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanBundleStore
    entries: dict[str, QueryPlanBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanBundle]:
        return self.inner.list()


def new_cached_query_plan_bundle_store(
    inner: MemoryQueryPlanBundleStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanBundleStore:
    return CachedQueryPlanBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanBundleQuery:
    """Selects query plan bundles. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanBundle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanBundle]) -> list[QueryPlanBundle]:
        matched: list[QueryPlanBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_bundles(store: QueryPlanBundleStore, query: QueryPlanBundleQuery) -> list[QueryPlanBundle]:
    return query.apply(store.list())


@dataclass
class QueryPlanBundleReport:
    """Totals of query plan bundles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_query_plan_bundle_report(title: str, items: list[QueryPlanBundle], clock: Clock) -> QueryPlanBundleReport:
    groups: dict[str, list[QueryPlanBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return QueryPlanBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanBundleService:
    """Moves query plan bundles through their life cycle and keeps a journal of what it did."""

    store: QueryPlanBundleStore
    validator: QueryPlanBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanBundleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanBundleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_bundle_service(store: QueryPlanBundleStore, clock: Clock) -> QueryPlanBundleService:
    return QueryPlanBundleService(
        store=store,
        validator=default_query_plan_bundle_validator(),
        clock=clock,
        journal=[],
    )


def query_plan_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16624.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16624.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_query_plan_bundle(score: float) -> str:
    """Names the band a query plan bundle score falls in."""
    if score < 29.9:
        return "high"
    if score < 31.9:
        return "elevated"
    if score < 80.6:
        return "ok"
    if score < 99.7:
        return "critical"
    return "minimal"


def query_plan_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
