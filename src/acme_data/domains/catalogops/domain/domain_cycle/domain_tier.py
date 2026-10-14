"""Domain tiers: the record, its stores, views, reports, and policies."""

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


class DomainTierStatus(StrEnum):
    """Where a domain tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainTier:
    """The record of a domain tier and its current status."""

    code: str
    name: str
    ceiling: float
    summary: str
    maximum: float
    priority: int
    ratio: float
    score: float
    contact_email: str
    created_at: int
    status: DomainTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainTierStatus) -> bool:
        match self.status:
            case DomainTierStatus.PLANNED:
                return next_ == DomainTierStatus.IN_PROGRESS
            case DomainTierStatus.SCHEDULED:
                match next_:
                    case DomainTierStatus.COMPLETED:
                        return True
                return False
            case DomainTierStatus.IN_PROGRESS:
                match next_:
                    case DomainTierStatus.COMPLETED | DomainTierStatus.CANCELLED:
                        return True
                return False
            case DomainTierStatus.COMPLETED:
                match next_:
                    case DomainTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(self.ratio + float(self.created_at), 2)

    def copy(self) -> DomainTier:
        return DomainTier(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            summary=self.summary,
            maximum=self.maximum,
            priority=self.priority,
            ratio=self.ratio,
            score=self.score,
            contact_email=self.contact_email,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_domain_tier(code: str, name: str) -> DomainTier:
    """Starts a domain tier in status planned."""
    return DomainTier(
        code=code,
        name=name,
        ceiling=0.0,
        summary="",
        maximum=0.0,
        priority=0,
        ratio=0.0,
        score=0.0,
        contact_email="",
        created_at=0,
        status=DomainTierStatus.PLANNED,
    )


class DomainTierStore(Protocol):
    """Keeps domain tiers by code."""

    def find(self, code: str) -> DomainTier | None: ...

    def save(self, item: DomainTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainTier]: ...


@dataclass
class MemoryDomainTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainTier]
    order: list[str]

    def find(self, code: str) -> DomainTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainTier) -> None:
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

    def list(self) -> list[DomainTier]:
        out: list[DomainTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_tier_store() -> DomainTierStore:
    return MemoryDomainTierStore(items={}, order=[])


@dataclass
class CachedDomainTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainTierStore
    entries: dict[str, DomainTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainTier]:
        return self.inner.list()


def new_cached_domain_tier_store(inner: MemoryDomainTierStore, ttl: int, clock: Clock) -> DomainTierStore:
    return CachedDomainTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainTierQuery:
    """Selects domain tiers. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainTier]) -> list[DomainTier]:
        matched: list[DomainTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_tiers(store: DomainTierStore, query: DomainTierQuery) -> list[DomainTier]:
    return query.apply(store.list())


@dataclass
class DomainTierView:
    """How screens and exports show a domain tier."""

    code: str
    name: str
    ceiling: str
    summary_text: str
    maximum: str
    priority: str
    ratio: str
    score: str
    contact_email_text: str
    created_at_text: str
    status_label: str


def to_domain_tier_view(item: DomainTier) -> DomainTierView:
    return DomainTierView(
        code=item.code,
        name=truncate(item.name, 80),
        ceiling=format(item.ceiling, ".2f"),
        summary_text=truncate(item.summary, 64),
        maximum=format(item.maximum, ".2f"),
        priority=str(item.priority),
        ratio=format(item.ratio, ".2f"),
        score=format(item.score, ".2f"),
        contact_email_text=item.contact_email,
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_domain_tier_views(items: list[DomainTier]) -> list[DomainTierView]:
    views: list[DomainTierView] = []
    for item in items:
        views.append(to_domain_tier_view(item))
    return views


def sum_domain_tier_view(view: DomainTierView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum)
    parsed_priority = int(view.priority)
    return parsed_ceiling + parsed_maximum + float(parsed_priority)


@dataclass
class DomainTierReport:
    """Totals of domain tiers by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_domain_tier_report(title: str, items: list[DomainTier], clock: Clock) -> DomainTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return DomainTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60876.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60876.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_domain_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def domain_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
