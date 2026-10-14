"""Pending snapshot forecasts: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingSnapshotForecastStatus(StrEnum):
    """Where a pending snapshot forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingSnapshotForecast:
    """One pending snapshot forecast, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    approved: bool
    capacity: int
    attempts: int
    pinned: bool
    contact_email: str
    status: PendingSnapshotForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotForecastStatus) -> bool:
        match self.status:
            case PendingSnapshotForecastStatus.IDLE:
                match next_:
                    case PendingSnapshotForecastStatus.DRAINING:
                        return True
                return False
            case PendingSnapshotForecastStatus.WARMING:
                return next_ == PendingSnapshotForecastStatus.READY or next_ == PendingSnapshotForecastStatus.DRAINING
            case PendingSnapshotForecastStatus.READY:
                match next_:
                    case PendingSnapshotForecastStatus.DRAINING | PendingSnapshotForecastStatus.STOPPED:
                        return True
                return False
            case PendingSnapshotForecastStatus.DRAINING:
                match next_:
                    case PendingSnapshotForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingSnapshotForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.capacity) - float(self.attempts), 2)

    def copy(self) -> PendingSnapshotForecast:
        return PendingSnapshotForecast(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            approved=self.approved,
            capacity=self.capacity,
            attempts=self.attempts,
            pinned=self.pinned,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_snapshot_forecast(code: str, label: str) -> PendingSnapshotForecast:
    """Starts a pending snapshot forecast in status idle."""
    return PendingSnapshotForecast(
        code=code,
        label=label,
        external_ref="",
        approved=False,
        capacity=0,
        attempts=0,
        pinned=False,
        contact_email="",
        status=PendingSnapshotForecastStatus.IDLE,
    )


class PendingSnapshotForecastStore(Protocol):
    """Keeps pending snapshot forecasts by code."""

    def find(self, code: str) -> PendingSnapshotForecast | None: ...

    def save(self, item: PendingSnapshotForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSnapshotForecast]: ...


@dataclass
class MemoryPendingSnapshotForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSnapshotForecast]
    order: list[str]

    def find(self, code: str) -> PendingSnapshotForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSnapshotForecast) -> None:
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

    def list(self) -> list[PendingSnapshotForecast]:
        out: list[PendingSnapshotForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_snapshot_forecast_store() -> PendingSnapshotForecastStore:
    return MemoryPendingSnapshotForecastStore(items={}, order=[])


@dataclass
class CachedPendingSnapshotForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSnapshotForecastStore
    entries: dict[str, PendingSnapshotForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSnapshotForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSnapshotForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSnapshotForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSnapshotForecast]:
        return self.inner.list()


def new_cached_pending_snapshot_forecast_store(
    inner: MemoryPendingSnapshotForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingSnapshotForecastStore:
    return CachedPendingSnapshotForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSnapshotForecastQuery:
    """Selects pending snapshot forecasts. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSnapshotForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSnapshotForecast]) -> list[PendingSnapshotForecast]:
        matched: list[PendingSnapshotForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_snapshot_forecasts(
    store: PendingSnapshotForecastStore,
    query: PendingSnapshotForecastQuery,
) -> list[PendingSnapshotForecast]:
    return query.apply(store.list())


@dataclass
class PendingSnapshotForecastView:
    """How screens and exports show a pending snapshot forecast."""

    code_text: str
    label_text: str
    external_ref_text: str
    approved: str
    capacity: str
    attempts: str
    pinned: str
    contact_email: str
    status_label: str


def to_pending_snapshot_forecast_view(item: PendingSnapshotForecast) -> PendingSnapshotForecastView:
    return PendingSnapshotForecastView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        external_ref_text=item.external_ref,
        approved=f"{item.approved}",
        capacity=str(item.capacity),
        attempts=str(item.attempts),
        pinned=f"{item.pinned}",
        contact_email=truncate(item.contact_email, 40),
        status_label=f"{item.status}".upper(),
    )


def to_pending_snapshot_forecast_views(items: list[PendingSnapshotForecast]) -> list[PendingSnapshotForecastView]:
    views: list[PendingSnapshotForecastView] = []
    for item in items:
        views.append(to_pending_snapshot_forecast_view(item))
    return views


def sum_pending_snapshot_forecast_view(view: PendingSnapshotForecastView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_attempts = int(view.attempts)
    return float(parsed_capacity) + float(parsed_attempts)


@dataclass
class PendingSnapshotForecastReport:
    """Totals of pending snapshot forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_snapshot_forecast_report(
    title: str,
    items: list[PendingSnapshotForecast],
    clock: Clock,
) -> PendingSnapshotForecastReport:
    groups: dict[str, list[PendingSnapshotForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingSnapshotForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PendingSnapshotForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_snapshot_forecast(score: float) -> str:
    """Names the band a pending snapshot forecast score falls in."""
    if score < 6.6:
        return "minimal"
    if score < 15.5:
        return "critical"
    if score < 71.2:
        return "medium"
    if score < 98.4:
        return "watch"
    return "ok"


def normalize_pending_snapshot_forecast_code(code: str) -> str:
    """Puts a pending snapshot forecast code in its canonical PSF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSF-"):
        return clean
    return f"PSF-{clean.replace(' ', '-')}"
