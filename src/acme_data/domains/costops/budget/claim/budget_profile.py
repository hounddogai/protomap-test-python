"""Budget profiles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetProfileStatus(StrEnum):
    """Where a budget profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BudgetProfile:
    """A budget profile. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    window_days: int
    capacity: int
    source: str
    status: BudgetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetProfileStatus) -> bool:
        match self.status:
            case BudgetProfileStatus.CREATED:
                return next_ == BudgetProfileStatus.PUBLISHED or next_ == BudgetProfileStatus.RETIRED
            case BudgetProfileStatus.VALIDATED:
                return next_ == BudgetProfileStatus.PUBLISHED or next_ == BudgetProfileStatus.RETIRED
            case BudgetProfileStatus.PUBLISHED:
                match next_:
                    case BudgetProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) - float(self.capacity), 2)

    def copy(self) -> BudgetProfile:
        return BudgetProfile(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            window_days=self.window_days,
            capacity=self.capacity,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_budget_profile(code: str, label: str) -> BudgetProfile:
    """Starts a budget profile in status created."""
    return BudgetProfile(
        code=code,
        label=label,
        batch_size=0,
        window_days=0,
        capacity=0,
        source="",
        status=BudgetProfileStatus.CREATED,
    )


class BudgetProfileStore(Protocol):
    """Keeps budget profiles by code."""

    def find(self, code: str) -> BudgetProfile | None: ...

    def save(self, item: BudgetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetProfile]: ...


@dataclass
class MemoryBudgetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetProfile]
    order: list[str]

    def find(self, code: str) -> BudgetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetProfile) -> None:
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

    def list(self) -> list[BudgetProfile]:
        out: list[BudgetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_profile_store() -> BudgetProfileStore:
    return MemoryBudgetProfileStore(items={}, order=[])


@dataclass
class CachedBudgetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetProfileStore
    entries: dict[str, BudgetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetProfile]:
        return self.inner.list()


def new_cached_budget_profile_store(inner: MemoryBudgetProfileStore, ttl: int, clock: Clock) -> BudgetProfileStore:
    return CachedBudgetProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetProfileQuery:
    """Selects budget profiles. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetProfile) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetProfile]) -> list[BudgetProfile]:
        matched: list[BudgetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_profiles(store: BudgetProfileStore, query: BudgetProfileQuery) -> list[BudgetProfile]:
    return query.apply(store.list())


@dataclass
class BudgetProfileView:
    """How screens and exports show a budget profile."""

    code: str
    label: str
    batch_size: str
    window_days: str
    capacity_text: str
    source_text: str
    status_label: str


def to_budget_profile_view(item: BudgetProfile) -> BudgetProfileView:
    return BudgetProfileView(
        code=truncate(item.code, 40),
        label=item.label,
        batch_size=str(item.batch_size),
        window_days=str(item.window_days),
        capacity_text=str(item.capacity),
        source_text=truncate(item.source, 64),
        status_label=f"{item.status}".upper(),
    )


def to_budget_profile_views(items: list[BudgetProfile]) -> list[BudgetProfileView]:
    views: list[BudgetProfileView] = []
    for item in items:
        views.append(to_budget_profile_view(item))
    return views


def sum_budget_profile_view(view: BudgetProfileView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_window_days = int(view.window_days)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_batch_size) + float(parsed_window_days) + float(parsed_capacity)


@dataclass
class BudgetProfileReport:
    """Totals of budget profiles by source."""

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


def build_budget_profile_report(title: str, items: list[BudgetProfile], clock: Clock) -> BudgetProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return BudgetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_budget_profile(score: float) -> str:
    """Names the band a budget profile score falls in."""
    if score < 56.1:
        return "ok"
    if score < 62.3:
        return "elevated"
    if score < 82.3:
        return "critical"
    if score < 98.2:
        return "low"
    return "high"
