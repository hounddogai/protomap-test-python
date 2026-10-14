"""Seasonal query cost thresholds: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.notice.legacy_budget_notice import legacy_budget_notice_weight
from acme_data.domains.costops.budget.notice.rolling_budget_draft import RollingBudgetDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalQueryCostThresholdStatus(StrEnum):
    """Where a seasonal query cost threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalQueryCostThreshold:
    """The record of a seasonal query cost threshold and its current status."""

    code: str
    name: str
    description: str
    owner_id: str
    active: bool
    floor_value: float
    phone: str
    status: SeasonalQueryCostThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryCostThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryCostThresholdStatus) -> bool:
        match self.status:
            case SeasonalQueryCostThresholdStatus.CREATED:
                return next_ == SeasonalQueryCostThresholdStatus.PUBLISHED or next_ == SeasonalQueryCostThresholdStatus.RETIRED
            case SeasonalQueryCostThresholdStatus.VALIDATED:
                return next_ == SeasonalQueryCostThresholdStatus.PUBLISHED
            case SeasonalQueryCostThresholdStatus.PUBLISHED:
                return next_ == SeasonalQueryCostThresholdStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalQueryCostThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query cost threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> SeasonalQueryCostThreshold:
        return SeasonalQueryCostThreshold(
            code=self.code,
            name=self.name,
            description=self.description,
            owner_id=self.owner_id,
            active=self.active,
            floor_value=self.floor_value,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_query_cost_threshold(code: str, name: str) -> SeasonalQueryCostThreshold:
    """Starts a seasonal query cost threshold in status created."""
    return SeasonalQueryCostThreshold(
        code=code,
        name=name,
        description="",
        owner_id="",
        active=False,
        floor_value=0.0,
        phone="",
        status=SeasonalQueryCostThresholdStatus.CREATED,
    )


class SeasonalQueryCostThresholdStore(Protocol):
    """Keeps seasonal query cost thresholds by code."""

    def find(self, code: str) -> SeasonalQueryCostThreshold | None: ...

    def save(self, item: SeasonalQueryCostThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryCostThreshold]: ...


@dataclass
class MemorySeasonalQueryCostThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryCostThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryCostThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryCostThreshold) -> None:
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

    def list(self) -> list[SeasonalQueryCostThreshold]:
        out: list[SeasonalQueryCostThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_cost_threshold_store() -> SeasonalQueryCostThresholdStore:
    return MemorySeasonalQueryCostThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryCostThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryCostThresholdStore
    entries: dict[str, SeasonalQueryCostThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryCostThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryCostThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryCostThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryCostThreshold]:
        return self.inner.list()


def new_cached_seasonal_query_cost_threshold_store(
    inner: MemorySeasonalQueryCostThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryCostThresholdStore:
    return CachedSeasonalQueryCostThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryCostThresholdQuery:
    """Selects seasonal query cost thresholds. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryCostThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryCostThreshold]) -> list[SeasonalQueryCostThreshold]:
        matched: list[SeasonalQueryCostThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_cost_thresholds(
    store: SeasonalQueryCostThresholdStore,
    query: SeasonalQueryCostThresholdQuery,
) -> list[SeasonalQueryCostThreshold]:
    return query.apply(store.list())


@dataclass
class SeasonalQueryCostThresholdView:
    """How screens and exports show a seasonal query cost threshold."""

    code_text: str
    name_text: str
    description_text: str
    owner_id: str
    active_text: str
    floor_value_text: str
    phone_text: str
    status_label: str


def to_seasonal_query_cost_threshold_view(item: SeasonalQueryCostThreshold) -> SeasonalQueryCostThresholdView:
    return SeasonalQueryCostThresholdView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        description_text=item.description,
        owner_id=truncate(item.owner_id, 120),
        active_text=f"{item.active}",
        floor_value_text=format(item.floor_value, ".2f"),
        phone_text=truncate(item.phone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_query_cost_threshold_views(
    items: list[SeasonalQueryCostThreshold],
) -> list[SeasonalQueryCostThresholdView]:
    views: list[SeasonalQueryCostThresholdView] = []
    for item in items:
        views.append(to_seasonal_query_cost_threshold_view(item))
    return views


def sum_seasonal_query_cost_threshold_view(view: SeasonalQueryCostThresholdView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    return parsed_floor_value


@dataclass
class SeasonalQueryCostThresholdReport:
    """Totals of seasonal query cost thresholds by name."""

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


def build_seasonal_query_cost_threshold_report(
    title: str,
    items: list[SeasonalQueryCostThreshold],
    clock: Clock,
) -> SeasonalQueryCostThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalQueryCostThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_query_cost_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-query-cost-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_query_cost_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_rolling_budget_drafts_for_threshold(items: list[RollingBudgetDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_seasonal_query_cost_thresholds_from_draft(
    items: list[RollingBudgetDraft],
) -> list[SeasonalQueryCostThreshold]:
    out: list[SeasonalQueryCostThreshold] = []
    for item in items:
        derived = new_seasonal_query_cost_threshold(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_seasonal_query_cost_threshold(item: SeasonalQueryCostThreshold) -> float:
    return legacy_budget_notice_weight(2, True)
