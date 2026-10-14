"""Default retention budgets: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultRetentionBudgetStatus(StrEnum):
    """Where a default retention budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultRetentionBudget:
    """A default retention budget. Its code is unique within a tenant."""

    code: str
    name: str
    floor_value: float
    drift: float
    row_count: int
    description: str
    region: str
    freshness_hours: int
    status: DefaultRetentionBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRetentionBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultRetentionBudgetStatus) -> bool:
        match self.status:
            case DefaultRetentionBudgetStatus.OPEN:
                return next_ == DefaultRetentionBudgetStatus.IN_REVIEW
            case DefaultRetentionBudgetStatus.IN_REVIEW:
                return next_ == DefaultRetentionBudgetStatus.RESOLVED or next_ == DefaultRetentionBudgetStatus.REOPENED
            case DefaultRetentionBudgetStatus.RESOLVED:
                match next_:
                    case DefaultRetentionBudgetStatus.REOPENED:
                        return True
                return False
            case DefaultRetentionBudgetStatus.REOPENED:
                return next_ == DefaultRetentionBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultRetentionBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default retention budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.drift * float(self.freshness_hours), 2)

    def copy(self) -> DefaultRetentionBudget:
        return DefaultRetentionBudget(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            drift=self.drift,
            row_count=self.row_count,
            description=self.description,
            region=self.region,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_retention_budget(code: str, name: str) -> DefaultRetentionBudget:
    """Starts a default retention budget in status open."""
    return DefaultRetentionBudget(
        code=code,
        name=name,
        floor_value=0.0,
        drift=0.0,
        row_count=0,
        description="",
        region="",
        freshness_hours=0,
        status=DefaultRetentionBudgetStatus.OPEN,
    )


class DefaultRetentionBudgetStore(Protocol):
    """Keeps default retention budgets by code."""

    def find(self, code: str) -> DefaultRetentionBudget | None: ...

    def save(self, item: DefaultRetentionBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRetentionBudget]: ...


@dataclass
class MemoryDefaultRetentionBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRetentionBudget]
    order: list[str]

    def find(self, code: str) -> DefaultRetentionBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRetentionBudget) -> None:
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

    def list(self) -> list[DefaultRetentionBudget]:
        out: list[DefaultRetentionBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_retention_budget_store() -> DefaultRetentionBudgetStore:
    return MemoryDefaultRetentionBudgetStore(items={}, order=[])


@dataclass
class CachedDefaultRetentionBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRetentionBudgetStore
    entries: dict[str, DefaultRetentionBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRetentionBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRetentionBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRetentionBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRetentionBudget]:
        return self.inner.list()


def new_cached_default_retention_budget_store(
    inner: MemoryDefaultRetentionBudgetStore,
    ttl: int,
    clock: Clock,
) -> DefaultRetentionBudgetStore:
    return CachedDefaultRetentionBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRetentionBudgetQuery:
    """Selects default retention budgets. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRetentionBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRetentionBudget]) -> list[DefaultRetentionBudget]:
        matched: list[DefaultRetentionBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_retention_budgets(
    store: DefaultRetentionBudgetStore,
    query: DefaultRetentionBudgetQuery,
) -> list[DefaultRetentionBudget]:
    return query.apply(store.list())


@dataclass
class DefaultRetentionBudgetReport:
    """Totals of default retention budgets by region."""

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


def build_default_retention_budget_report(
    title: str,
    items: list[DefaultRetentionBudget],
    clock: Clock,
) -> DefaultRetentionBudgetReport:
    groups: dict[str, list[DefaultRetentionBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultRetentionBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DefaultRetentionBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_retention_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_default_retention_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-retention-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_retention_budget_code(code: str) -> str:
    """Puts a default retention budget code in its canonical DRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DRB-"):
        return clean
    return f"DRB-{clean.replace(' ', '-')}"


def default_retention_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
