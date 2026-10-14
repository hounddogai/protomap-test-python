"""Tiered storage tier forecasts: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_snapshot.budget_target import BudgetTarget
from acme_data.domains.costops.budget.budget_snapshot.manual_budget_rollup import classify_manual_budget_rollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredStorageTierForecastStatus(StrEnum):
    """Where a tiered storage tier forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredStorageTierForecast:
    """A tiered storage tier forecast. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    dataset_id: str
    notes: str
    amount: float
    model_id: str
    revision: int
    maximum: float
    status: TieredStorageTierForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStorageTierForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredStorageTierForecastStatus) -> bool:
        match self.status:
            case TieredStorageTierForecastStatus.CREATED:
                match next_:
                    case TieredStorageTierForecastStatus.VALIDATED | TieredStorageTierForecastStatus.RETIRED:
                        return True
                return False
            case TieredStorageTierForecastStatus.VALIDATED:
                match next_:
                    case TieredStorageTierForecastStatus.RETIRED:
                        return True
                return False
            case TieredStorageTierForecastStatus.PUBLISHED:
                return next_ == TieredStorageTierForecastStatus.RETIRED
        return False

    def move_to(self, next_: TieredStorageTierForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered storage tier forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'tiered storage tier forecast'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.amount * self.maximum, 2)

    def copy(self) -> TieredStorageTierForecast:
        return TieredStorageTierForecast(
            code=self.code,
            name=self.name,
            currency=self.currency,
            dataset_id=self.dataset_id,
            notes=self.notes,
            amount=self.amount,
            model_id=self.model_id,
            revision=self.revision,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_storage_tier_forecast(code: str, name: str) -> TieredStorageTierForecast:
    """Starts a tiered storage tier forecast in status created."""
    return TieredStorageTierForecast(
        code=code,
        name=name,
        currency="",
        dataset_id="",
        notes="",
        amount=0.0,
        model_id="",
        revision=0,
        maximum=0.0,
        status=TieredStorageTierForecastStatus.CREATED,
    )


class TieredStorageTierForecastStore(Protocol):
    """Keeps tiered storage tier forecasts by code."""

    def find(self, code: str) -> TieredStorageTierForecast | None: ...

    def save(self, item: TieredStorageTierForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStorageTierForecast]: ...


@dataclass
class MemoryTieredStorageTierForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStorageTierForecast]
    order: list[str]

    def find(self, code: str) -> TieredStorageTierForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStorageTierForecast) -> None:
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

    def list(self) -> list[TieredStorageTierForecast]:
        out: list[TieredStorageTierForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_storage_tier_forecast_store() -> TieredStorageTierForecastStore:
    return MemoryTieredStorageTierForecastStore(items={}, order=[])


@dataclass
class CachedTieredStorageTierForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStorageTierForecastStore
    entries: dict[str, TieredStorageTierForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStorageTierForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStorageTierForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStorageTierForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStorageTierForecast]:
        return self.inner.list()


def new_cached_tiered_storage_tier_forecast_store(
    inner: MemoryTieredStorageTierForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredStorageTierForecastStore:
    return CachedTieredStorageTierForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredStorageTierForecastQuery:
    """Selects tiered storage tier forecasts. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStorageTierForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStorageTierForecast]) -> list[TieredStorageTierForecast]:
        matched: list[TieredStorageTierForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_storage_tier_forecasts(
    store: TieredStorageTierForecastStore,
    query: TieredStorageTierForecastQuery,
) -> list[TieredStorageTierForecast]:
    return query.apply(store.list())


class TieredStorageTierForecastStep(Protocol):
    """One step of the tiered storage tier forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float: ...


@dataclass
class MinimumTieredStorageTierForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredStorageTierForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameTieredStorageTierForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredStorageTierForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStorageTierForecastMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingTieredStorageTierForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredStorageTierForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStorageTierForecastEngine:
    """Runs the tiered storage tier forecast steps in order and keeps a trace of each."""

    steps: list[TieredStorageTierForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredStorageTierForecast) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[TieredStorageTierForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_storage_tier_forecast_engine() -> TieredStorageTierForecastEngine:
    return TieredStorageTierForecastEngine(
        steps=[MinimumTieredStorageTierForecastAdjuster(minimum=28.3), CapTieredStorageTierForecastAdjuster(cap=28302.0), NameTieredStorageTierForecastAdjuster(factors={"retail": 1.22, "north": 1.07}), PercentTieredStorageTierForecastAdjuster(percent=-7.3), TieredStorageTierForecastMaximumOffsetAdjuster(weight=1.21), RoundingTieredStorageTierForecastAdjuster(step=0.25)],
        trace=[],
        floor=1.8,
        ceiling=76812.7,
    )


def probe_tiered_storage_tier_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-storage-tier-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_storage_tier_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_budget_targets_for_forecast(items: list[BudgetTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_tiered_storage_tier_forecasts_from_target(items: list[BudgetTarget]) -> list[TieredStorageTierForecast]:
    out: list[TieredStorageTierForecast] = []
    for item in items:
        derived = new_tiered_storage_tier_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_tiered_storage_tier_forecast(item: TieredStorageTierForecast) -> str:
    return classify_manual_budget_rollup(item.effective_volume())
