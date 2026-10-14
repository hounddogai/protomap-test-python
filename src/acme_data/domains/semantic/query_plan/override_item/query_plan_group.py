"""Query plan groups: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanGroupStatus(StrEnum):
    """Where a query plan group is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanGroup:
    """A query plan group. Its code is unique within a tenant."""

    code: str
    label: str
    null_ratio: float
    reviewer: str
    created_at: int
    score: float
    model_id: str
    rate: float
    schema_version: int
    external_ref: str
    status: QueryPlanGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanGroupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanGroupStatus) -> bool:
        match self.status:
            case QueryPlanGroupStatus.PLANNED:
                match next_:
                    case QueryPlanGroupStatus.SCHEDULED | QueryPlanGroupStatus.CANCELLED:
                        return True
                return False
            case QueryPlanGroupStatus.SCHEDULED:
                match next_:
                    case QueryPlanGroupStatus.COMPLETED | QueryPlanGroupStatus.CANCELLED:
                        return True
                return False
            case QueryPlanGroupStatus.IN_PROGRESS:
                return next_ == QueryPlanGroupStatus.COMPLETED or next_ == QueryPlanGroupStatus.CANCELLED
            case QueryPlanGroupStatus.COMPLETED:
                match next_:
                    case QueryPlanGroupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'query plan group'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.score + float(self.created_at), 2)

    def copy(self) -> QueryPlanGroup:
        return QueryPlanGroup(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            reviewer=self.reviewer,
            created_at=self.created_at,
            score=self.score,
            model_id=self.model_id,
            rate=self.rate,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_group(code: str, label: str) -> QueryPlanGroup:
    """Starts a query plan group in status planned."""
    return QueryPlanGroup(
        code=code,
        label=label,
        null_ratio=0.0,
        reviewer="",
        created_at=0,
        score=0.0,
        model_id="",
        rate=0.0,
        schema_version=0,
        external_ref="",
        status=QueryPlanGroupStatus.PLANNED,
    )


class QueryPlanGroupStore(Protocol):
    """Keeps query plan groups by code."""

    def find(self, code: str) -> QueryPlanGroup | None: ...

    def save(self, item: QueryPlanGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanGroup]: ...


@dataclass
class MemoryQueryPlanGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanGroup]
    order: list[str]

    def find(self, code: str) -> QueryPlanGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanGroup) -> None:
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

    def list(self) -> list[QueryPlanGroup]:
        out: list[QueryPlanGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_group_store() -> QueryPlanGroupStore:
    return MemoryQueryPlanGroupStore(items={}, order=[])


@dataclass
class CachedQueryPlanGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanGroupStore
    entries: dict[str, QueryPlanGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanGroup]:
        return self.inner.list()


def new_cached_query_plan_group_store(
    inner: MemoryQueryPlanGroupStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanGroupStore:
    return CachedQueryPlanGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanGroupQuery:
    """Selects query plan groups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanGroup]) -> list[QueryPlanGroup]:
        matched: list[QueryPlanGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_groups(store: QueryPlanGroupStore, query: QueryPlanGroupQuery) -> list[QueryPlanGroup]:
    return query.apply(store.list())


@dataclass
class QueryPlanGroupView:
    """How screens and exports show a query plan group."""

    code: str
    label: str
    null_ratio: str
    reviewer_text: str
    created_at: str
    score: str
    model_id: str
    rate: str
    schema_version: str
    external_ref_text: str
    status_label: str


def to_query_plan_group_view(item: QueryPlanGroup) -> QueryPlanGroupView:
    return QueryPlanGroupView(
        code=item.code,
        label=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        reviewer_text=truncate(item.reviewer, 64),
        created_at=str(item.created_at),
        score=format(item.score, ".2f"),
        model_id=item.model_id,
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_group_views(items: list[QueryPlanGroup]) -> list[QueryPlanGroupView]:
    views: list[QueryPlanGroupView] = []
    for item in items:
        views.append(to_query_plan_group_view(item))
    return views


def sum_query_plan_group_view(view: QueryPlanGroupView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_created_at = int(view.created_at)
    parsed_score = float(view.score)
    return parsed_null_ratio + float(parsed_created_at) + parsed_score


@dataclass
class QueryPlanGroupReport:
    """Totals of query plan groups by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_query_plan_group_report(title: str, items: list[QueryPlanGroup], clock: Clock) -> QueryPlanGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_plan_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9487.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9487.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_query_plan_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_query_plan_group(score: float) -> str:
    """Names the band a query plan group score falls in."""
    if score < 45.0:
        return "high"
    if score < 56.0:
        return "elevated"
    return "ok"


def query_plan_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
