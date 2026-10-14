"""Batched view budgets: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedViewBudgetStatus(StrEnum):
    """Where a batched view budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedViewBudget:
    """A batched view budget. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    visible: bool
    rate: float
    contact_email: str
    maximum: float
    external_ref: str
    drift: float
    status: BatchedViewBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedViewBudgetStatus) -> bool:
        match self.status:
            case BatchedViewBudgetStatus.OPEN:
                match next_:
                    case BatchedViewBudgetStatus.ARCHIVED:
                        return True
                return False
            case BatchedViewBudgetStatus.IN_REVIEW:
                return next_ == BatchedViewBudgetStatus.RESOLVED or next_ == BatchedViewBudgetStatus.ARCHIVED
            case BatchedViewBudgetStatus.RESOLVED:
                return next_ == BatchedViewBudgetStatus.REOPENED
            case BatchedViewBudgetStatus.REOPENED:
                match next_:
                    case BatchedViewBudgetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedViewBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(self.drift - self.rate, 2)

    def copy(self) -> BatchedViewBudget:
        return BatchedViewBudget(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            visible=self.visible,
            rate=self.rate,
            contact_email=self.contact_email,
            maximum=self.maximum,
            external_ref=self.external_ref,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_view_budget(code: str, title: str) -> BatchedViewBudget:
    """Starts a batched view budget in status open."""
    return BatchedViewBudget(
        code=code,
        title=title,
        model_id="",
        visible=False,
        rate=0.0,
        contact_email="",
        maximum=0.0,
        external_ref="",
        drift=0.0,
        status=BatchedViewBudgetStatus.OPEN,
    )


class BatchedViewBudgetStore(Protocol):
    """Keeps batched view budgets by code."""

    def find(self, code: str) -> BatchedViewBudget | None: ...

    def save(self, item: BatchedViewBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewBudget]: ...


@dataclass
class MemoryBatchedViewBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewBudget]
    order: list[str]

    def find(self, code: str) -> BatchedViewBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewBudget) -> None:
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

    def list(self) -> list[BatchedViewBudget]:
        out: list[BatchedViewBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_budget_store() -> BatchedViewBudgetStore:
    return MemoryBatchedViewBudgetStore(items={}, order=[])


@dataclass
class CachedBatchedViewBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewBudgetStore
    entries: dict[str, BatchedViewBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewBudget]:
        return self.inner.list()


def new_cached_batched_view_budget_store(
    inner: MemoryBatchedViewBudgetStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewBudgetStore:
    return CachedBatchedViewBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedViewBudgetQuery:
    """Selects batched view budgets. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewBudget]) -> list[BatchedViewBudget]:
        matched: list[BatchedViewBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_budgets(
    store: BatchedViewBudgetStore,
    query: BatchedViewBudgetQuery,
) -> list[BatchedViewBudget]:
    return query.apply(store.list())


@dataclass
class BatchedViewBudgetView:
    """How screens and exports show a batched view budget."""

    code_text: str
    title: str
    model_id: str
    visible_text: str
    rate_text: str
    contact_email_text: str
    maximum: str
    external_ref_text: str
    drift: str
    status_label: str


def to_batched_view_budget_view(item: BatchedViewBudget) -> BatchedViewBudgetView:
    return BatchedViewBudgetView(
        code_text=item.code,
        title=item.title,
        model_id=item.model_id,
        visible_text=f"{item.visible}",
        rate_text=format(item.rate, ".2f"),
        contact_email_text=truncate(item.contact_email, 64),
        maximum=format(item.maximum, ".2f"),
        external_ref_text=item.external_ref,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_view_budget_views(items: list[BatchedViewBudget]) -> list[BatchedViewBudgetView]:
    views: list[BatchedViewBudgetView] = []
    for item in items:
        views.append(to_batched_view_budget_view(item))
    return views


def sum_batched_view_budget_view(view: BatchedViewBudgetView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_maximum = float(view.maximum)
    parsed_drift = float(view.drift)
    return parsed_rate + parsed_maximum + parsed_drift


@dataclass
class BatchedViewBudgetReport:
    """Totals of batched view budgets by title."""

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


def build_batched_view_budget_report(
    title: str,
    items: list[BatchedViewBudget],
    clock: Clock,
) -> BatchedViewBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedViewBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_view_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_view_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-view-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
