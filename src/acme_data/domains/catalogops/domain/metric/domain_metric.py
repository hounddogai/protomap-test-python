"""Domain metrics: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainMetricStatus(StrEnum):
    """Where a domain metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainMetric:
    """One domain metric, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    priority: int
    amount: float
    notes: str
    status: DomainMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainMetricStatus) -> bool:
        match self.status:
            case DomainMetricStatus.OPEN:
                return next_ == DomainMetricStatus.ARCHIVED
            case DomainMetricStatus.IN_REVIEW:
                return next_ == DomainMetricStatus.REOPENED or next_ == DomainMetricStatus.ARCHIVED
            case DomainMetricStatus.RESOLVED:
                match next_:
                    case DomainMetricStatus.REOPENED | DomainMetricStatus.ARCHIVED:
                        return True
                return False
            case DomainMetricStatus.REOPENED:
                return next_ == DomainMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'domain metric'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.priority) - self.amount, 2)

    def copy(self) -> DomainMetric:
        return DomainMetric(
            code=self.code,
            name=self.name,
            region=self.region,
            priority=self.priority,
            amount=self.amount,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_domain_metric(code: str, name: str) -> DomainMetric:
    """Starts a domain metric in status open."""
    return DomainMetric(
        code=code,
        name=name,
        region="",
        priority=0,
        amount=0.0,
        notes="",
        status=DomainMetricStatus.OPEN,
    )


class DomainMetricStore(Protocol):
    """Keeps domain metrics by code."""

    def find(self, code: str) -> DomainMetric | None: ...

    def save(self, item: DomainMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainMetric]: ...


@dataclass
class MemoryDomainMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainMetric]
    order: list[str]

    def find(self, code: str) -> DomainMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainMetric) -> None:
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

    def list(self) -> list[DomainMetric]:
        out: list[DomainMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_metric_store() -> DomainMetricStore:
    return MemoryDomainMetricStore(items={}, order=[])


@dataclass
class CachedDomainMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainMetricStore
    entries: dict[str, DomainMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainMetric]:
        return self.inner.list()


def new_cached_domain_metric_store(inner: MemoryDomainMetricStore, ttl: int, clock: Clock) -> DomainMetricStore:
    return CachedDomainMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainMetricQuery:
    """Selects domain metrics. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainMetric]) -> list[DomainMetric]:
        matched: list[DomainMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_metrics(store: DomainMetricStore, query: DomainMetricQuery) -> list[DomainMetric]:
    return query.apply(store.list())


@dataclass
class DomainMetricReport:
    """Totals of domain metrics by region."""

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


def build_domain_metric_report(title: str, items: list[DomainMetric], clock: Clock) -> DomainMetricReport:
    groups: dict[str, list[DomainMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return DomainMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def domain_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51090.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51090.0:
            break
        spent += amount
        accepted += 1
    return accepted
