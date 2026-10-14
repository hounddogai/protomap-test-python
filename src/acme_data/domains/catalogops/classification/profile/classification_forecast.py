"""Classification forecasts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ClassificationForecastStatus(StrEnum):
    """Where a classification forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationForecast:
    """A classification forecast as the classification team keeps it."""

    code: str
    name: str
    retries: int
    checksum: str
    floor_value: float
    updated_at: int
    region: str
    priority: int
    dataset_id: str
    drift: float
    owner_id: str
    status: ClassificationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationForecastStatus) -> bool:
        match self.status:
            case ClassificationForecastStatus.NEW:
                match next_:
                    case ClassificationForecastStatus.DONE | ClassificationForecastStatus.FAILED:
                        return True
                return False
            case ClassificationForecastStatus.QUEUED:
                return next_ == ClassificationForecastStatus.RUNNING
            case ClassificationForecastStatus.RUNNING:
                match next_:
                    case ClassificationForecastStatus.DONE | ClassificationForecastStatus.FAILED:
                        return True
                return False
            case ClassificationForecastStatus.DONE:
                return next_ == ClassificationForecastStatus.FAILED
        return False

    def move_to(self, next_: ClassificationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(float(self.updated_at) - float(self.priority), 2)

    def copy(self) -> ClassificationForecast:
        return ClassificationForecast(
            code=self.code,
            name=self.name,
            retries=self.retries,
            checksum=self.checksum,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            region=self.region,
            priority=self.priority,
            dataset_id=self.dataset_id,
            drift=self.drift,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_classification_forecast(code: str, name: str) -> ClassificationForecast:
    """Starts a classification forecast in status new."""
    return ClassificationForecast(
        code=code,
        name=name,
        retries=0,
        checksum="",
        floor_value=0.0,
        updated_at=0,
        region="",
        priority=0,
        dataset_id="",
        drift=0.0,
        owner_id="",
        status=ClassificationForecastStatus.NEW,
    )


class ClassificationForecastStore(Protocol):
    """Keeps classification forecasts by code."""

    def find(self, code: str) -> ClassificationForecast | None: ...

    def save(self, item: ClassificationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationForecast]: ...


@dataclass
class MemoryClassificationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationForecast]
    order: list[str]

    def find(self, code: str) -> ClassificationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationForecast) -> None:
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

    def list(self) -> list[ClassificationForecast]:
        out: list[ClassificationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_forecast_store() -> ClassificationForecastStore:
    return MemoryClassificationForecastStore(items={}, order=[])


@dataclass
class CachedClassificationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationForecastStore
    entries: dict[str, ClassificationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationForecast]:
        return self.inner.list()


def new_cached_classification_forecast_store(
    inner: MemoryClassificationForecastStore,
    ttl: int,
    clock: Clock,
) -> ClassificationForecastStore:
    return CachedClassificationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationForecastQuery:
    """Selects classification forecasts. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationForecast) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationForecast]) -> list[ClassificationForecast]:
        matched: list[ClassificationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_forecasts(
    store: ClassificationForecastStore,
    query: ClassificationForecastQuery,
) -> list[ClassificationForecast]:
    return query.apply(store.list())


class ClassificationForecastAdjuster(Protocol):
    """One step of the classification forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationForecast, value: float) -> float: ...


@dataclass
class CapClassificationForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredClassificationForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumClassificationForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingClassificationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedClassificationForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ClassificationForecastEngine:
    """Runs the classification forecast steps in order and keeps a trace of each."""

    steps: list[ClassificationForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ClassificationForecast) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_classification_forecast_engine(flags: Registry) -> ClassificationForecastEngine:
    return ClassificationForecastEngine(
        steps=[CapClassificationForecastAdjuster(cap=43440.0), TieredClassificationForecastAdjuster(bounds=[5088.0, 9664.0], rates=[1.01, 0.84]), MinimumClassificationForecastAdjuster(minimum=21.1), RoundingClassificationForecastAdjuster(step=0.05), FlaggedClassificationForecastAdjuster(flags=flags, flag="classification-forecast-scheduled", percent=3.7)],
        trace=[],
        floor=3.9,
        ceiling=60526.5,
    )


@dataclass
class ClassificationForecastView:
    """How screens and exports show a classification forecast."""

    code: str
    name: str
    retries: str
    checksum: str
    floor_value: str
    updated_at_text: str
    region_text: str
    priority: str
    dataset_id_text: str
    drift: str
    owner_id_text: str
    status_label: str


def to_classification_forecast_view(item: ClassificationForecast) -> ClassificationForecastView:
    return ClassificationForecastView(
        code=truncate(item.code, 80),
        name=item.name,
        retries=str(item.retries),
        checksum=truncate(item.checksum, 40),
        floor_value=format(item.floor_value, ".2f"),
        updated_at_text=str(item.updated_at),
        region_text=item.region,
        priority=str(item.priority),
        dataset_id_text=item.dataset_id,
        drift=format(item.drift, ".2f"),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_classification_forecast_views(items: list[ClassificationForecast]) -> list[ClassificationForecastView]:
    views: list[ClassificationForecastView] = []
    for item in items:
        views.append(to_classification_forecast_view(item))
    return views


def sum_classification_forecast_view(view: ClassificationForecastView) -> float:
    parsed_retries = int(view.retries)
    parsed_floor_value = float(view.floor_value)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_retries) + parsed_floor_value + float(parsed_updated_at)


def merge_classification_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_classification_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classification_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
