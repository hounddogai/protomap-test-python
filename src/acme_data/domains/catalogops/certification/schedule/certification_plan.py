"""Certification plans: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationPlanStatus(StrEnum):
    """Where a certification plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationPlan:
    """A certification plan as the certification team keeps it."""

    code: str
    label: str
    amount: float
    source: str
    reviewer: str
    status: CertificationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationPlanStatus) -> bool:
        match self.status:
            case CertificationPlanStatus.PLANNED:
                match next_:
                    case CertificationPlanStatus.SCHEDULED | CertificationPlanStatus.CANCELLED:
                        return True
                return False
            case CertificationPlanStatus.SCHEDULED:
                return next_ == CertificationPlanStatus.CANCELLED
            case CertificationPlanStatus.IN_PROGRESS:
                match next_:
                    case CertificationPlanStatus.CANCELLED:
                        return True
                return False
            case CertificationPlanStatus.COMPLETED:
                match next_:
                    case CertificationPlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'certification plan'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CertificationPlan:
        return CertificationPlan(
            code=self.code,
            label=self.label,
            amount=self.amount,
            source=self.source,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_certification_plan(code: str, label: str) -> CertificationPlan:
    """Starts a certification plan in status planned."""
    return CertificationPlan(
        code=code,
        label=label,
        amount=0.0,
        source="",
        reviewer="",
        status=CertificationPlanStatus.PLANNED,
    )


class CertificationPlanStore(Protocol):
    """Keeps certification plans by code."""

    def find(self, code: str) -> CertificationPlan | None: ...

    def save(self, item: CertificationPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationPlan]: ...


@dataclass
class MemoryCertificationPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationPlan]
    order: list[str]

    def find(self, code: str) -> CertificationPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationPlan) -> None:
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

    def list(self) -> list[CertificationPlan]:
        out: list[CertificationPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_plan_store() -> CertificationPlanStore:
    return MemoryCertificationPlanStore(items={}, order=[])


@dataclass
class CachedCertificationPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationPlanStore
    entries: dict[str, CertificationPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationPlan]:
        return self.inner.list()


def new_cached_certification_plan_store(
    inner: MemoryCertificationPlanStore,
    ttl: int,
    clock: Clock,
) -> CertificationPlanStore:
    return CachedCertificationPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CertificationPlanQuery:
    """Selects certification plans. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationPlan]) -> list[CertificationPlan]:
        matched: list[CertificationPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_plans(
    store: CertificationPlanStore,
    query: CertificationPlanQuery,
) -> list[CertificationPlan]:
    return query.apply(store.list())


@dataclass
class CertificationPlanReport:
    """Totals of certification plans by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_certification_plan_report(
    title: str,
    items: list[CertificationPlan],
    clock: Clock,
) -> CertificationPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CertificationPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43707.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43707.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_certification_plan(score: float) -> str:
    """Names the band a certification plan score falls in."""
    if score < 60.6:
        return "minimal"
    if score < 68.4:
        return "medium"
    if score < 78.5:
        return "elevated"
    if score < 85.7:
        return "ok"
    return "low"


def certification_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
