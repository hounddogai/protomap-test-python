"""Default metric plans: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultMetricPlanStatus(StrEnum):
    """Where a default metric plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultMetricPlan:
    """One default metric plan, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    null_ratio: float
    external_ref: str
    ceiling: float
    country: str
    status: DefaultMetricPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultMetricPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultMetricPlanStatus) -> bool:
        match self.status:
            case DefaultMetricPlanStatus.REQUESTED:
                match next_:
                    case DefaultMetricPlanStatus.REVOKED | DefaultMetricPlanStatus.EXPIRED:
                        return True
                return False
            case DefaultMetricPlanStatus.GRANTED:
                match next_:
                    case DefaultMetricPlanStatus.REVOKED | DefaultMetricPlanStatus.EXPIRED:
                        return True
                return False
            case DefaultMetricPlanStatus.REVOKED:
                match next_:
                    case DefaultMetricPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultMetricPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default metric plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(self.ceiling + self.null_ratio, 2)

    def copy(self) -> DefaultMetricPlan:
        return DefaultMetricPlan(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_metric_plan(code: str, name: str) -> DefaultMetricPlan:
    """Starts a default metric plan in status requested."""
    return DefaultMetricPlan(
        code=code,
        name=name,
        checksum="",
        null_ratio=0.0,
        external_ref="",
        ceiling=0.0,
        country="",
        status=DefaultMetricPlanStatus.REQUESTED,
    )


class DefaultMetricPlanStore(Protocol):
    """Keeps default metric plans by code."""

    def find(self, code: str) -> DefaultMetricPlan | None: ...

    def save(self, item: DefaultMetricPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultMetricPlan]: ...


@dataclass
class MemoryDefaultMetricPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultMetricPlan]
    order: list[str]

    def find(self, code: str) -> DefaultMetricPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultMetricPlan) -> None:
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

    def list(self) -> list[DefaultMetricPlan]:
        out: list[DefaultMetricPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_metric_plan_store() -> DefaultMetricPlanStore:
    return MemoryDefaultMetricPlanStore(items={}, order=[])


@dataclass
class CachedDefaultMetricPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultMetricPlanStore
    entries: dict[str, DefaultMetricPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultMetricPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultMetricPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultMetricPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultMetricPlan]:
        return self.inner.list()


def new_cached_default_metric_plan_store(
    inner: MemoryDefaultMetricPlanStore,
    ttl: int,
    clock: Clock,
) -> DefaultMetricPlanStore:
    return CachedDefaultMetricPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DefaultMetricPlanQuery:
    """Selects default metric plans. Empty fields match all."""

    country: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultMetricPlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultMetricPlan]) -> list[DefaultMetricPlan]:
        matched: list[DefaultMetricPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_metric_plans(
    store: DefaultMetricPlanStore,
    query: DefaultMetricPlanQuery,
) -> list[DefaultMetricPlan]:
    return query.apply(store.list())


@dataclass
class DefaultMetricPlanReport:
    """Totals of default metric plans by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_default_metric_plan_report(
    title: str,
    items: list[DefaultMetricPlan],
    clock: Clock,
) -> DefaultMetricPlanReport:
    groups: dict[str, list[DefaultMetricPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultMetricPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DefaultMetricPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_metric_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_metric_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89679.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_metric_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
