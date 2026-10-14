"""Adaptive budget estimates: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class AdaptiveBudgetEstimateStatus(StrEnum):
    """Where a adaptive budget estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveBudgetEstimate:
    """A adaptive budget estimate as the budget team keeps it."""

    code: str
    title: str
    reviewer: str
    label: str
    quantity: int
    status: AdaptiveBudgetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveBudgetEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveBudgetEstimateStatus) -> bool:
        match self.status:
            case AdaptiveBudgetEstimateStatus.DRAFT:
                match next_:
                    case AdaptiveBudgetEstimateStatus.ACTIVE:
                        return True
                return False
            case AdaptiveBudgetEstimateStatus.PENDING:
                return next_ == AdaptiveBudgetEstimateStatus.SUSPENDED or next_ == AdaptiveBudgetEstimateStatus.CLOSED
            case AdaptiveBudgetEstimateStatus.ACTIVE:
                match next_:
                    case AdaptiveBudgetEstimateStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveBudgetEstimateStatus.SUSPENDED:
                match next_:
                    case AdaptiveBudgetEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveBudgetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive budget estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive budget estimate'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveBudgetEstimate:
        return AdaptiveBudgetEstimate(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            label=self.label,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_budget_estimate(code: str, title: str) -> AdaptiveBudgetEstimate:
    """Starts a adaptive budget estimate in status draft."""
    return AdaptiveBudgetEstimate(
        code=code,
        title=title,
        reviewer="",
        label="",
        quantity=0,
        status=AdaptiveBudgetEstimateStatus.DRAFT,
    )


class AdaptiveBudgetEstimateStore(Protocol):
    """Keeps adaptive budget estimates by code."""

    def find(self, code: str) -> AdaptiveBudgetEstimate | None: ...

    def save(self, item: AdaptiveBudgetEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveBudgetEstimate]: ...


@dataclass
class MemoryAdaptiveBudgetEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveBudgetEstimate]
    order: list[str]

    def find(self, code: str) -> AdaptiveBudgetEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveBudgetEstimate) -> None:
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

    def list(self) -> list[AdaptiveBudgetEstimate]:
        out: list[AdaptiveBudgetEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_budget_estimate_store() -> AdaptiveBudgetEstimateStore:
    return MemoryAdaptiveBudgetEstimateStore(items={}, order=[])


@dataclass
class CachedAdaptiveBudgetEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveBudgetEstimateStore
    entries: dict[str, AdaptiveBudgetEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveBudgetEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveBudgetEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveBudgetEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveBudgetEstimate]:
        return self.inner.list()


def new_cached_adaptive_budget_estimate_store(
    inner: MemoryAdaptiveBudgetEstimateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveBudgetEstimateStore:
    return CachedAdaptiveBudgetEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveBudgetEstimateQuery:
    """Selects adaptive budget estimates. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveBudgetEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveBudgetEstimate]) -> list[AdaptiveBudgetEstimate]:
        matched: list[AdaptiveBudgetEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_budget_estimates(
    store: AdaptiveBudgetEstimateStore,
    query: AdaptiveBudgetEstimateQuery,
) -> list[AdaptiveBudgetEstimate]:
    return query.apply(store.list())


@dataclass
class AdaptiveBudgetEstimateView:
    """How screens and exports show a adaptive budget estimate."""

    code_text: str
    title_text: str
    reviewer_text: str
    label: str
    quantity: str
    status_label: str


def to_adaptive_budget_estimate_view(item: AdaptiveBudgetEstimate) -> AdaptiveBudgetEstimateView:
    return AdaptiveBudgetEstimateView(
        code_text=item.code,
        title_text=truncate(item.title, 64),
        reviewer_text=item.reviewer,
        label=item.label,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_budget_estimate_views(items: list[AdaptiveBudgetEstimate]) -> list[AdaptiveBudgetEstimateView]:
    views: list[AdaptiveBudgetEstimateView] = []
    for item in items:
        views.append(to_adaptive_budget_estimate_view(item))
    return views


def sum_adaptive_budget_estimate_view(view: AdaptiveBudgetEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def adaptive_budget_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9620.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9620.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_budget_estimate(score: float) -> str:
    """Names the band a adaptive budget estimate score falls in."""
    if score < 41.7:
        return "high"
    if score < 92.4:
        return "elevated"
    return "low"
