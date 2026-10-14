"""Global consent forecasts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalConsentForecastStatus(StrEnum):
    """Where a global consent forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalConsentForecast:
    """The record of a global consent forecast and its current status."""

    code: str
    title: str
    updated_at: int
    archived: bool
    notes: str
    checksum: str
    column: str
    created_at: int
    status: GlobalConsentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConsentForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalConsentForecastStatus) -> bool:
        match self.status:
            case GlobalConsentForecastStatus.CREATED:
                return next_ == GlobalConsentForecastStatus.PUBLISHED
            case GlobalConsentForecastStatus.VALIDATED:
                match next_:
                    case GlobalConsentForecastStatus.PUBLISHED | GlobalConsentForecastStatus.RETIRED:
                        return True
                return False
            case GlobalConsentForecastStatus.PUBLISHED:
                return next_ == GlobalConsentForecastStatus.RETIRED
        return False

    def move_to(self, next_: GlobalConsentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global consent forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.created_at) - float(self.updated_at), 2)

    def copy(self) -> GlobalConsentForecast:
        return GlobalConsentForecast(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            archived=self.archived,
            notes=self.notes,
            checksum=self.checksum,
            column=self.column,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_consent_forecast(code: str, title: str) -> GlobalConsentForecast:
    """Starts a global consent forecast in status created."""
    return GlobalConsentForecast(
        code=code,
        title=title,
        updated_at=0,
        archived=False,
        notes="",
        checksum="",
        column="",
        created_at=0,
        status=GlobalConsentForecastStatus.CREATED,
    )


class GlobalConsentForecastStore(Protocol):
    """Keeps global consent forecasts by code."""

    def find(self, code: str) -> GlobalConsentForecast | None: ...

    def save(self, item: GlobalConsentForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConsentForecast]: ...


@dataclass
class MemoryGlobalConsentForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConsentForecast]
    order: list[str]

    def find(self, code: str) -> GlobalConsentForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConsentForecast) -> None:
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

    def list(self) -> list[GlobalConsentForecast]:
        out: list[GlobalConsentForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_consent_forecast_store() -> GlobalConsentForecastStore:
    return MemoryGlobalConsentForecastStore(items={}, order=[])


@dataclass
class CachedGlobalConsentForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConsentForecastStore
    entries: dict[str, GlobalConsentForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConsentForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConsentForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConsentForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConsentForecast]:
        return self.inner.list()


def new_cached_global_consent_forecast_store(
    inner: MemoryGlobalConsentForecastStore,
    ttl: int,
    clock: Clock,
) -> GlobalConsentForecastStore:
    return CachedGlobalConsentForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConsentForecastQuery:
    """Selects global consent forecasts. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConsentForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConsentForecast]) -> list[GlobalConsentForecast]:
        matched: list[GlobalConsentForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_consent_forecasts(
    store: GlobalConsentForecastStore,
    query: GlobalConsentForecastQuery,
) -> list[GlobalConsentForecast]:
    return query.apply(store.list())


class GlobalConsentForecastModifier(Protocol):
    """One step of the global consent forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalConsentForecast, value: float) -> float: ...


@dataclass
class RoundingGlobalConsentForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalConsentForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleGlobalConsentForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalConsentForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalConsentForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalConsentForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalConsentForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalConsentForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalConsentForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalConsentForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalConsentForecastEngine:
    """Runs the global consent forecast steps in order and keeps a trace of each."""

    steps: list[GlobalConsentForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalConsentForecast) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalConsentForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_consent_forecast_engine() -> GlobalConsentForecastEngine:
    return GlobalConsentForecastEngine(
        steps=[RoundingGlobalConsentForecastAdjuster(step=5.0), TitleGlobalConsentForecastAdjuster(factors={"online": 1.02, "central": 0.89}), CapGlobalConsentForecastAdjuster(cap=5176.0), PercentGlobalConsentForecastAdjuster(percent=1.3), MinimumGlobalConsentForecastAdjuster(minimum=6.5)],
        trace=[],
        floor=0.8,
        ceiling=66202.3,
    )


@dataclass
class GlobalConsentForecastView:
    """How screens and exports show a global consent forecast."""

    code_text: str
    title: str
    updated_at: str
    archived_text: str
    notes: str
    checksum: str
    column: str
    created_at: str
    status_label: str


def to_global_consent_forecast_view(item: GlobalConsentForecast) -> GlobalConsentForecastView:
    return GlobalConsentForecastView(
        code_text=item.code,
        title=item.title,
        updated_at=str(item.updated_at),
        archived_text=f"{item.archived}",
        notes=item.notes,
        checksum=item.checksum,
        column=item.column,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_consent_forecast_views(items: list[GlobalConsentForecast]) -> list[GlobalConsentForecastView]:
    views: list[GlobalConsentForecastView] = []
    for item in items:
        views.append(to_global_consent_forecast_view(item))
    return views


def sum_global_consent_forecast_view(view: GlobalConsentForecastView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_created_at = int(view.created_at)
    return float(parsed_updated_at) + float(parsed_created_at)


def global_consent_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40670.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40670.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_consent_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
