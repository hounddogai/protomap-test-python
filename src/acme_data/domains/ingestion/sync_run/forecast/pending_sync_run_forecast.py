"""Pending sync run forecasts: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_entry.global_mapping_entry import classify_global_mapping_entry
from acme_data.domains.ingestion.mapping.mapping_entry.mapping_forecast import MappingForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PendingSyncRunForecastStatus(StrEnum):
    """Where a pending sync run forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingSyncRunForecast:
    """A pending sync run forecast. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    weight: float
    watermark: int
    archived: bool
    cost: float
    phone: str
    model_id: str
    status: PendingSyncRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSyncRunForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingSyncRunForecastStatus) -> bool:
        match self.status:
            case PendingSyncRunForecastStatus.PROPOSED:
                match next_:
                    case PendingSyncRunForecastStatus.APPROVED:
                        return True
                return False
            case PendingSyncRunForecastStatus.APPROVED:
                match next_:
                    case PendingSyncRunForecastStatus.WITHDRAWN:
                        return True
                return False
            case PendingSyncRunForecastStatus.REJECTED:
                return next_ == PendingSyncRunForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingSyncRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending sync run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.watermark) - self.cost, 2)

    def copy(self) -> PendingSyncRunForecast:
        return PendingSyncRunForecast(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            weight=self.weight,
            watermark=self.watermark,
            archived=self.archived,
            cost=self.cost,
            phone=self.phone,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_sync_run_forecast(code: str, name: str) -> PendingSyncRunForecast:
    """Starts a pending sync run forecast in status proposed."""
    return PendingSyncRunForecast(
        code=code,
        name=name,
        feature_name="",
        weight=0.0,
        watermark=0,
        archived=False,
        cost=0.0,
        phone="",
        model_id="",
        status=PendingSyncRunForecastStatus.PROPOSED,
    )


class PendingSyncRunForecastStore(Protocol):
    """Keeps pending sync run forecasts by code."""

    def find(self, code: str) -> PendingSyncRunForecast | None: ...

    def save(self, item: PendingSyncRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSyncRunForecast]: ...


@dataclass
class MemoryPendingSyncRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSyncRunForecast]
    order: list[str]

    def find(self, code: str) -> PendingSyncRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSyncRunForecast) -> None:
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

    def list(self) -> list[PendingSyncRunForecast]:
        out: list[PendingSyncRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_sync_run_forecast_store() -> PendingSyncRunForecastStore:
    return MemoryPendingSyncRunForecastStore(items={}, order=[])


@dataclass
class CachedPendingSyncRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSyncRunForecastStore
    entries: dict[str, PendingSyncRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSyncRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSyncRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSyncRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSyncRunForecast]:
        return self.inner.list()


def new_cached_pending_sync_run_forecast_store(
    inner: MemoryPendingSyncRunForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingSyncRunForecastStore:
    return CachedPendingSyncRunForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSyncRunForecastQuery:
    """Selects pending sync run forecasts. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSyncRunForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSyncRunForecast]) -> list[PendingSyncRunForecast]:
        matched: list[PendingSyncRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_sync_run_forecasts(
    store: PendingSyncRunForecastStore,
    query: PendingSyncRunForecastQuery,
) -> list[PendingSyncRunForecast]:
    return query.apply(store.list())


@dataclass
class PendingSyncRunForecastView:
    """How screens and exports show a pending sync run forecast."""

    code_text: str
    name_text: str
    feature_name_text: str
    weight: str
    watermark: str
    archived_text: str
    cost: str
    phone: str
    model_id_text: str
    status_label: str


def to_pending_sync_run_forecast_view(item: PendingSyncRunForecast) -> PendingSyncRunForecastView:
    return PendingSyncRunForecastView(
        code_text=item.code,
        name_text=item.name,
        feature_name_text=truncate(item.feature_name, 80),
        weight=format(item.weight, ".2f"),
        watermark=str(item.watermark),
        archived_text=f"{item.archived}",
        cost=format(item.cost, ".2f"),
        phone=truncate(item.phone, 64),
        model_id_text=truncate(item.model_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_pending_sync_run_forecast_views(items: list[PendingSyncRunForecast]) -> list[PendingSyncRunForecastView]:
    views: list[PendingSyncRunForecastView] = []
    for item in items:
        views.append(to_pending_sync_run_forecast_view(item))
    return views


def sum_pending_sync_run_forecast_view(view: PendingSyncRunForecastView) -> float:
    parsed_weight = float(view.weight)
    parsed_watermark = int(view.watermark)
    parsed_cost = float(view.cost)
    return parsed_weight + float(parsed_watermark) + parsed_cost


def pending_sync_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_pending_sync_run_forecast_code(code: str) -> str:
    """Puts a pending sync run forecast code in its canonical PSRF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSRF-"):
        return clean
    return f"PSRF-{clean.replace(' ', '-')}"


def merge_pending_sync_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_sync_run_forecast(score: float) -> str:
    """Names the band a pending sync run forecast score falls in."""
    if score < 16.3:
        return "minimal"
    if score < 41.0:
        return "low"
    return "watch"


def summarize_mapping_forecasts_for_forecast(items: list[MappingForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_sync_run_forecasts_from_forecast(items: list[MappingForecast]) -> list[PendingSyncRunForecast]:
    out: list[PendingSyncRunForecast] = []
    for item in items:
        derived = new_pending_sync_run_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_pending_sync_run_forecast_extra(item: PendingSyncRunForecast) -> str:
    return classify_global_mapping_entry(item.effective_load())
