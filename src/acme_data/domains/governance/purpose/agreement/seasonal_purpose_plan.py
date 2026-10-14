"""Seasonal purpose plans: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalPurposePlanStatus(StrEnum):
    """Where a seasonal purpose plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalPurposePlan:
    """One seasonal purpose plan, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    null_ratio: float
    partition: str
    duration_minutes: int
    status: SeasonalPurposePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPurposePlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPurposePlanStatus) -> bool:
        match self.status:
            case SeasonalPurposePlanStatus.OPEN:
                match next_:
                    case SeasonalPurposePlanStatus.ARCHIVED:
                        return True
                return False
            case SeasonalPurposePlanStatus.IN_REVIEW:
                match next_:
                    case SeasonalPurposePlanStatus.REOPENED:
                        return True
                return False
            case SeasonalPurposePlanStatus.RESOLVED:
                return next_ == SeasonalPurposePlanStatus.REOPENED or next_ == SeasonalPurposePlanStatus.ARCHIVED
            case SeasonalPurposePlanStatus.REOPENED:
                return next_ == SeasonalPurposePlanStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalPurposePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal purpose plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(self.null_ratio - float(self.duration_minutes), 2)

    def copy(self) -> SeasonalPurposePlan:
        return SeasonalPurposePlan(
            code=self.code,
            name=self.name,
            unit=self.unit,
            null_ratio=self.null_ratio,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_purpose_plan(code: str, name: str) -> SeasonalPurposePlan:
    """Starts a seasonal purpose plan in status open."""
    return SeasonalPurposePlan(
        code=code,
        name=name,
        unit="",
        null_ratio=0.0,
        partition="",
        duration_minutes=0,
        status=SeasonalPurposePlanStatus.OPEN,
    )


class SeasonalPurposePlanStore(Protocol):
    """Keeps seasonal purpose plans by code."""

    def find(self, code: str) -> SeasonalPurposePlan | None: ...

    def save(self, item: SeasonalPurposePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPurposePlan]: ...


@dataclass
class MemorySeasonalPurposePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPurposePlan]
    order: list[str]

    def find(self, code: str) -> SeasonalPurposePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPurposePlan) -> None:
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

    def list(self) -> list[SeasonalPurposePlan]:
        out: list[SeasonalPurposePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_purpose_plan_store() -> SeasonalPurposePlanStore:
    return MemorySeasonalPurposePlanStore(items={}, order=[])


@dataclass
class CachedSeasonalPurposePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPurposePlanStore
    entries: dict[str, SeasonalPurposePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPurposePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPurposePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPurposePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPurposePlan]:
        return self.inner.list()


def new_cached_seasonal_purpose_plan_store(
    inner: MemorySeasonalPurposePlanStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPurposePlanStore:
    return CachedSeasonalPurposePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPurposePlanQuery:
    """Selects seasonal purpose plans. Empty fields match all."""

    unit: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPurposePlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPurposePlan]) -> list[SeasonalPurposePlan]:
        matched: list[SeasonalPurposePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_purpose_plans(
    store: SeasonalPurposePlanStore,
    query: SeasonalPurposePlanQuery,
) -> list[SeasonalPurposePlan]:
    return query.apply(store.list())


@dataclass
class SeasonalPurposePlanReport:
    """Totals of seasonal purpose plans by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_seasonal_purpose_plan_report(
    title: str,
    items: list[SeasonalPurposePlan],
    clock: Clock,
) -> SeasonalPurposePlanReport:
    groups: dict[str, list[SeasonalPurposePlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalPurposePlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return SeasonalPurposePlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_purpose_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_seasonal_purpose_plan_code(code: str) -> str:
    """Puts a seasonal purpose plan code in its canonical SPP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPP-"):
        return clean
    return f"SPP-{clean.replace(' ', '-')}"


def classify_seasonal_purpose_plan(score: float) -> str:
    """Names the band a seasonal purpose plan score falls in."""
    if score < 37.6:
        return "watch"
    if score < 49.9:
        return "critical"
    if score < 96.1:
        return "elevated"
    return "high"
