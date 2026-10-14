"""Idle cluster budgets: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterBudgetStatus(StrEnum):
    """Where a idle cluster budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterBudget:
    """One idle cluster budget, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    window_days: int
    attributes: dict[str, str]
    summary: str
    region: str
    status: IdleClusterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterBudgetStatus) -> bool:
        match self.status:
            case IdleClusterBudgetStatus.OPEN:
                return next_ == IdleClusterBudgetStatus.RESOLVED
            case IdleClusterBudgetStatus.IN_REVIEW:
                match next_:
                    case IdleClusterBudgetStatus.RESOLVED | IdleClusterBudgetStatus.REOPENED:
                        return True
                return False
            case IdleClusterBudgetStatus.RESOLVED:
                match next_:
                    case IdleClusterBudgetStatus.REOPENED:
                        return True
                return False
            case IdleClusterBudgetStatus.REOPENED:
                return next_ == IdleClusterBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: IdleClusterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.window_days) - float(self.capacity), 2)

    def copy(self) -> IdleClusterBudget:
        return IdleClusterBudget(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            window_days=self.window_days,
            attributes=self.attributes,
            summary=self.summary,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_idle_cluster_budget(code: str, label: str) -> IdleClusterBudget:
    """Starts a idle cluster budget in status open."""
    return IdleClusterBudget(
        code=code,
        label=label,
        capacity=0,
        window_days=0,
        attributes={},
        summary="",
        region="",
        status=IdleClusterBudgetStatus.OPEN,
    )


class IdleClusterBudgetStore(Protocol):
    """Keeps idle cluster budgets by code."""

    def find(self, code: str) -> IdleClusterBudget | None: ...

    def save(self, item: IdleClusterBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterBudget]: ...


@dataclass
class MemoryIdleClusterBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterBudget]
    order: list[str]

    def find(self, code: str) -> IdleClusterBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterBudget) -> None:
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

    def list(self) -> list[IdleClusterBudget]:
        out: list[IdleClusterBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_budget_store() -> IdleClusterBudgetStore:
    return MemoryIdleClusterBudgetStore(items={}, order=[])


@dataclass
class CachedIdleClusterBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterBudgetStore
    entries: dict[str, IdleClusterBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterBudget]:
        return self.inner.list()


def new_cached_idle_cluster_budget_store(
    inner: MemoryIdleClusterBudgetStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterBudgetStore:
    return CachedIdleClusterBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterBudgetQuery:
    """Selects idle cluster budgets. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterBudget]) -> list[IdleClusterBudget]:
        matched: list[IdleClusterBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_budgets(
    store: IdleClusterBudgetStore,
    query: IdleClusterBudgetQuery,
) -> list[IdleClusterBudget]:
    return query.apply(store.list())


@dataclass
class IdleClusterBudgetView:
    """How screens and exports show a idle cluster budget."""

    code: str
    label_text: str
    capacity: str
    window_days_text: str
    summary_text: str
    region_text: str
    status_label: str


def to_idle_cluster_budget_view(item: IdleClusterBudget) -> IdleClusterBudgetView:
    return IdleClusterBudgetView(
        code=item.code,
        label_text=truncate(item.label, 120),
        capacity=str(item.capacity),
        window_days_text=str(item.window_days),
        summary_text=truncate(item.summary, 40),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_budget_views(items: list[IdleClusterBudget]) -> list[IdleClusterBudgetView]:
    views: list[IdleClusterBudgetView] = []
    for item in items:
        views.append(to_idle_cluster_budget_view(item))
    return views


def sum_idle_cluster_budget_view(view: IdleClusterBudgetView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_capacity) + float(parsed_window_days)


@dataclass
class IdleClusterBudgetReport:
    """Totals of idle cluster budgets by region."""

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


def build_idle_cluster_budget_report(
    title: str,
    items: list[IdleClusterBudget],
    clock: Clock,
) -> IdleClusterBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def idle_cluster_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_idle_cluster_budget_code(code: str) -> str:
    """Puts a idle cluster budget code in its canonical ICB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICB-"):
        return clean
    return f"ICB-{clean.replace(' ', '-')}"


def merge_idle_cluster_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_idle_cluster_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
