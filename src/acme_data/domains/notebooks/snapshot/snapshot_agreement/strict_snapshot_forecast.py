"""Strict snapshot forecasts: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_schedule.adaptive_export_mapping import (
    adaptive_export_mapping_weight,
)
from acme_data.domains.notebooks.export_item.export_schedule.primary_export_schedule import PrimaryExportSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictSnapshotForecastStatus(StrEnum):
    """Where a strict snapshot forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictSnapshotForecast:
    """A strict snapshot forecast. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    currency: str
    budget: float
    owner_team: str
    discount: float
    status: StrictSnapshotForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotForecastStatus) -> bool:
        match self.status:
            case StrictSnapshotForecastStatus.PLANNED:
                match next_:
                    case StrictSnapshotForecastStatus.SCHEDULED | StrictSnapshotForecastStatus.COMPLETED:
                        return True
                return False
            case StrictSnapshotForecastStatus.SCHEDULED:
                match next_:
                    case StrictSnapshotForecastStatus.COMPLETED:
                        return True
                return False
            case StrictSnapshotForecastStatus.IN_PROGRESS:
                match next_:
                    case StrictSnapshotForecastStatus.COMPLETED:
                        return True
                return False
            case StrictSnapshotForecastStatus.COMPLETED:
                match next_:
                    case StrictSnapshotForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSnapshotForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(float(self.updated_at) + self.discount, 2)

    def copy(self) -> StrictSnapshotForecast:
        return StrictSnapshotForecast(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            currency=self.currency,
            budget=self.budget,
            owner_team=self.owner_team,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_snapshot_forecast(code: str, name: str) -> StrictSnapshotForecast:
    """Starts a strict snapshot forecast in status planned."""
    return StrictSnapshotForecast(
        code=code,
        name=name,
        updated_at=0,
        currency="",
        budget=0.0,
        owner_team="",
        discount=0.0,
        status=StrictSnapshotForecastStatus.PLANNED,
    )


class StrictSnapshotForecastStore(Protocol):
    """Keeps strict snapshot forecasts by code."""

    def find(self, code: str) -> StrictSnapshotForecast | None: ...

    def save(self, item: StrictSnapshotForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotForecast]: ...


@dataclass
class MemoryStrictSnapshotForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotForecast]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotForecast) -> None:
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

    def list(self) -> list[StrictSnapshotForecast]:
        out: list[StrictSnapshotForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_forecast_store() -> StrictSnapshotForecastStore:
    return MemoryStrictSnapshotForecastStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotForecastStore
    entries: dict[str, StrictSnapshotForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotForecast]:
        return self.inner.list()


def new_cached_strict_snapshot_forecast_store(
    inner: MemoryStrictSnapshotForecastStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotForecastStore:
    return CachedStrictSnapshotForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotForecastQuery:
    """Selects strict snapshot forecasts. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotForecast]) -> list[StrictSnapshotForecast]:
        matched: list[StrictSnapshotForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_forecasts(
    store: StrictSnapshotForecastStore,
    query: StrictSnapshotForecastQuery,
) -> list[StrictSnapshotForecast]:
    return query.apply(store.list())


@dataclass
class StrictSnapshotForecastView:
    """How screens and exports show a strict snapshot forecast."""

    code_text: str
    name_text: str
    updated_at_text: str
    currency_text: str
    budget: str
    owner_team: str
    discount: str
    status_label: str


def to_strict_snapshot_forecast_view(item: StrictSnapshotForecast) -> StrictSnapshotForecastView:
    return StrictSnapshotForecastView(
        code_text=item.code,
        name_text=item.name,
        updated_at_text=str(item.updated_at),
        currency_text=item.currency,
        budget=format(item.budget, ".2f"),
        owner_team=item.owner_team,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_forecast_views(items: list[StrictSnapshotForecast]) -> list[StrictSnapshotForecastView]:
    views: list[StrictSnapshotForecastView] = []
    for item in items:
        views.append(to_strict_snapshot_forecast_view(item))
    return views


def sum_strict_snapshot_forecast_view(view: StrictSnapshotForecastView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    return float(parsed_updated_at) + parsed_budget + parsed_discount


@dataclass
class StrictSnapshotForecastReport:
    """Totals of strict snapshot forecasts by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_strict_snapshot_forecast_report(
    title: str,
    items: list[StrictSnapshotForecast],
    clock: Clock,
) -> StrictSnapshotForecastReport:
    groups: dict[str, list[StrictSnapshotForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictSnapshotForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return StrictSnapshotForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_snapshot_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-snapshot-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_snapshot_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_snapshot_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_primary_export_schedules_for_forecast(items: list[PrimaryExportSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_snapshot_forecasts_from_schedule(
    items: list[PrimaryExportSchedule],
) -> list[StrictSnapshotForecast]:
    out: list[StrictSnapshotForecast] = []
    for item in items:
        derived = new_strict_snapshot_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_strict_snapshot_forecast(item: StrictSnapshotForecast) -> float:
    return adaptive_export_mapping_weight(1, True)
