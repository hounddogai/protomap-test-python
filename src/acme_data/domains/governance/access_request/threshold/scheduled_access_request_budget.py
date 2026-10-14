"""Scheduled access request budgets: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledAccessRequestBudgetStatus(StrEnum):
    """Where a scheduled access request budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledAccessRequestBudget:
    """One scheduled access request budget, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    notes: str
    country: str
    ratio: float
    score: float
    pinned: bool
    priority: int
    threshold: float
    ceiling: float
    status: ScheduledAccessRequestBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAccessRequestBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAccessRequestBudgetStatus) -> bool:
        match self.status:
            case ScheduledAccessRequestBudgetStatus.DRAFT:
                return next_ == ScheduledAccessRequestBudgetStatus.PENDING or next_ == ScheduledAccessRequestBudgetStatus.CLOSED
            case ScheduledAccessRequestBudgetStatus.PENDING:
                match next_:
                    case ScheduledAccessRequestBudgetStatus.ACTIVE | ScheduledAccessRequestBudgetStatus.SUSPENDED:
                        return True
                return False
            case ScheduledAccessRequestBudgetStatus.ACTIVE:
                return next_ == ScheduledAccessRequestBudgetStatus.SUSPENDED or next_ == ScheduledAccessRequestBudgetStatus.CLOSED
            case ScheduledAccessRequestBudgetStatus.SUSPENDED:
                return next_ == ScheduledAccessRequestBudgetStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledAccessRequestBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled access request budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(self.threshold * self.score, 2)

    def copy(self) -> ScheduledAccessRequestBudget:
        return ScheduledAccessRequestBudget(
            code=self.code,
            title=self.title,
            retries=self.retries,
            notes=self.notes,
            country=self.country,
            ratio=self.ratio,
            score=self.score,
            pinned=self.pinned,
            priority=self.priority,
            threshold=self.threshold,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_access_request_budget(code: str, title: str) -> ScheduledAccessRequestBudget:
    """Starts a scheduled access request budget in status draft."""
    return ScheduledAccessRequestBudget(
        code=code,
        title=title,
        retries=0,
        notes="",
        country="",
        ratio=0.0,
        score=0.0,
        pinned=False,
        priority=0,
        threshold=0.0,
        ceiling=0.0,
        status=ScheduledAccessRequestBudgetStatus.DRAFT,
    )


class ScheduledAccessRequestBudgetStore(Protocol):
    """Keeps scheduled access request budgets by code."""

    def find(self, code: str) -> ScheduledAccessRequestBudget | None: ...

    def save(self, item: ScheduledAccessRequestBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAccessRequestBudget]: ...


@dataclass
class MemoryScheduledAccessRequestBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAccessRequestBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledAccessRequestBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAccessRequestBudget) -> None:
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

    def list(self) -> list[ScheduledAccessRequestBudget]:
        out: list[ScheduledAccessRequestBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_access_request_budget_store() -> ScheduledAccessRequestBudgetStore:
    return MemoryScheduledAccessRequestBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledAccessRequestBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAccessRequestBudgetStore
    entries: dict[str, ScheduledAccessRequestBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAccessRequestBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAccessRequestBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAccessRequestBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAccessRequestBudget]:
        return self.inner.list()


def new_cached_scheduled_access_request_budget_store(
    inner: MemoryScheduledAccessRequestBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAccessRequestBudgetStore:
    return CachedScheduledAccessRequestBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAccessRequestBudgetQuery:
    """Selects scheduled access request budgets. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAccessRequestBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAccessRequestBudget]) -> list[ScheduledAccessRequestBudget]:
        matched: list[ScheduledAccessRequestBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_access_request_budgets(
    store: ScheduledAccessRequestBudgetStore,
    query: ScheduledAccessRequestBudgetQuery,
) -> list[ScheduledAccessRequestBudget]:
    return query.apply(store.list())


@dataclass
class ScheduledAccessRequestBudgetView:
    """How screens and exports show a scheduled access request budget."""

    code: str
    title_text: str
    retries: str
    notes: str
    country: str
    ratio: str
    score: str
    pinned: str
    priority: str
    threshold_text: str
    ceiling: str
    status_label: str


def to_scheduled_access_request_budget_view(item: ScheduledAccessRequestBudget) -> ScheduledAccessRequestBudgetView:
    return ScheduledAccessRequestBudgetView(
        code=truncate(item.code, 64),
        title_text=item.title,
        retries=str(item.retries),
        notes=truncate(item.notes, 64),
        country=item.country,
        ratio=format(item.ratio, ".2f"),
        score=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        priority=str(item.priority),
        threshold_text=format(item.threshold, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_access_request_budget_views(
    items: list[ScheduledAccessRequestBudget],
) -> list[ScheduledAccessRequestBudgetView]:
    views: list[ScheduledAccessRequestBudgetView] = []
    for item in items:
        views.append(to_scheduled_access_request_budget_view(item))
    return views


def sum_scheduled_access_request_budget_view(view: ScheduledAccessRequestBudgetView) -> float:
    parsed_retries = int(view.retries)
    parsed_ratio = float(view.ratio)
    parsed_score = float(view.score)
    return float(parsed_retries) + parsed_ratio + parsed_score


def scheduled_access_request_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_access_request_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2599.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2599.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_access_request_budget(score: float) -> str:
    """Names the band a scheduled access request budget score falls in."""
    if score < 3.8:
        return "high"
    if score < 50.5:
        return "medium"
    return "watch"
