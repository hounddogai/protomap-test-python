"""Metric ledgers: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MetricLedgerStatus(StrEnum):
    """Where a metric ledger is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricLedger:
    """One metric ledger, with what the planners need to act on it."""

    code: str
    title: str
    accuracy: float
    budget: float
    ceiling: float
    country: str
    expires_at: int
    status: MetricLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricLedgerStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricLedgerStatus) -> bool:
        match self.status:
            case MetricLedgerStatus.NEW:
                match next_:
                    case MetricLedgerStatus.QUEUED | MetricLedgerStatus.FAILED:
                        return True
                return False
            case MetricLedgerStatus.QUEUED:
                match next_:
                    case MetricLedgerStatus.DONE:
                        return True
                return False
            case MetricLedgerStatus.RUNNING:
                match next_:
                    case MetricLedgerStatus.DONE | MetricLedgerStatus.FAILED:
                        return True
                return False
            case MetricLedgerStatus.DONE:
                match next_:
                    case MetricLedgerStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) * self.accuracy, 2)

    def copy(self) -> MetricLedger:
        return MetricLedger(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            budget=self.budget,
            ceiling=self.ceiling,
            country=self.country,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_metric_ledger(code: str, title: str) -> MetricLedger:
    """Starts a metric ledger in status new."""
    return MetricLedger(
        code=code,
        title=title,
        accuracy=0.0,
        budget=0.0,
        ceiling=0.0,
        country="",
        expires_at=0,
        status=MetricLedgerStatus.NEW,
    )


class MetricLedgerStore(Protocol):
    """Keeps metric ledgers by code."""

    def find(self, code: str) -> MetricLedger | None: ...

    def save(self, item: MetricLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricLedger]: ...


@dataclass
class MemoryMetricLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricLedger]
    order: list[str]

    def find(self, code: str) -> MetricLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricLedger) -> None:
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

    def list(self) -> list[MetricLedger]:
        out: list[MetricLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_ledger_store() -> MetricLedgerStore:
    return MemoryMetricLedgerStore(items={}, order=[])


@dataclass
class CachedMetricLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricLedgerStore
    entries: dict[str, MetricLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricLedger]:
        return self.inner.list()


def new_cached_metric_ledger_store(inner: MemoryMetricLedgerStore, ttl: int, clock: Clock) -> MetricLedgerStore:
    return CachedMetricLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricLedgerQuery:
    """Selects metric ledgers. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricLedger) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricLedger]) -> list[MetricLedger]:
        matched: list[MetricLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_ledgers(store: MetricLedgerStore, query: MetricLedgerQuery) -> list[MetricLedger]:
    return query.apply(store.list())


@dataclass
class MetricLedgerView:
    """How screens and exports show a metric ledger."""

    code: str
    title_text: str
    accuracy: str
    budget: str
    ceiling_text: str
    country: str
    expires_at: str
    status_label: str


def to_metric_ledger_view(item: MetricLedger) -> MetricLedgerView:
    return MetricLedgerView(
        code=item.code,
        title_text=item.title,
        accuracy=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        country=item.country,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_metric_ledger_views(items: list[MetricLedger]) -> list[MetricLedgerView]:
    views: list[MetricLedgerView] = []
    for item in items:
        views.append(to_metric_ledger_view(item))
    return views


def sum_metric_ledger_view(view: MetricLedgerView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_accuracy + parsed_budget + parsed_ceiling


def metric_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def metric_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98663.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_metric_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def metric_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
