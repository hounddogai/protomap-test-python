"""Weighted audit forecasts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedAuditForecastStatus(StrEnum):
    """Where a weighted audit forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedAuditForecast:
    """A weighted audit forecast. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    owner_id: str
    threshold: float
    null_ratio: float
    created_at: int
    window_days: int
    column: str
    status: WeightedAuditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditForecastStatus) -> bool:
        match self.status:
            case WeightedAuditForecastStatus.IDLE:
                return next_ == WeightedAuditForecastStatus.WARMING or next_ == WeightedAuditForecastStatus.STOPPED
            case WeightedAuditForecastStatus.WARMING:
                match next_:
                    case WeightedAuditForecastStatus.DRAINING:
                        return True
                return False
            case WeightedAuditForecastStatus.READY:
                return next_ == WeightedAuditForecastStatus.STOPPED
            case WeightedAuditForecastStatus.DRAINING:
                match next_:
                    case WeightedAuditForecastStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAuditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.null_ratio - float(self.created_at), 2)

    def copy(self) -> WeightedAuditForecast:
        return WeightedAuditForecast(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            owner_id=self.owner_id,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            created_at=self.created_at,
            window_days=self.window_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_audit_forecast(code: str, name: str) -> WeightedAuditForecast:
    """Starts a weighted audit forecast in status idle."""
    return WeightedAuditForecast(
        code=code,
        name=name,
        quantity=0,
        owner_id="",
        threshold=0.0,
        null_ratio=0.0,
        created_at=0,
        window_days=0,
        column="",
        status=WeightedAuditForecastStatus.IDLE,
    )


class WeightedAuditForecastRule(Protocol):
    """A rule a weighted audit forecast must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditForecast) -> list[str]: ...


@dataclass
class WeightedAuditForecastCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAuditForecast) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedAuditForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class WeightedAuditForecastRequiredOwnerIdRule:
    message: str

    def check(self, item: WeightedAuditForecast) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAuditForecast) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditForecastValidator:
    """Runs every rule of a weighted audit forecast."""

    rules: list[WeightedAuditForecastRule]

    def validate(self, item: WeightedAuditForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAuditForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_forecast_validator() -> WeightedAuditForecastValidator:
    return WeightedAuditForecastValidator(
        rules=[WeightedAuditForecastCreatedAtRangeRule(min=32, max=1000), WeightedAuditForecastAllowedNameRule(allowed=["manual", "seasonal"]), WeightedAuditForecastRequiredOwnerIdRule(message="weighted audit forecast needs this field"), WeightedAuditForecastThresholdRangeRule(min=6.0, max=4055.9)],
    )


class WeightedAuditForecastStore(Protocol):
    """Keeps weighted audit forecasts by code."""

    def find(self, code: str) -> WeightedAuditForecast | None: ...

    def save(self, item: WeightedAuditForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditForecast]: ...


@dataclass
class MemoryWeightedAuditForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditForecast]
    order: list[str]

    def find(self, code: str) -> WeightedAuditForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditForecast) -> None:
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

    def list(self) -> list[WeightedAuditForecast]:
        out: list[WeightedAuditForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_forecast_store() -> WeightedAuditForecastStore:
    return MemoryWeightedAuditForecastStore(items={}, order=[])


@dataclass
class CachedWeightedAuditForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditForecastStore
    entries: dict[str, WeightedAuditForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditForecast]:
        return self.inner.list()


def new_cached_weighted_audit_forecast_store(
    inner: MemoryWeightedAuditForecastStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditForecastStore:
    return CachedWeightedAuditForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditForecastQuery:
    """Selects weighted audit forecasts. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditForecast]) -> list[WeightedAuditForecast]:
        matched: list[WeightedAuditForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_forecasts(
    store: WeightedAuditForecastStore,
    query: WeightedAuditForecastQuery,
) -> list[WeightedAuditForecast]:
    return query.apply(store.list())


class WeightedAuditForecastStep(Protocol):
    """One step of the weighted audit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAuditForecast, value: float) -> float: ...


@dataclass
class NameWeightedAuditForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedAuditForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedAuditForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedAuditForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedAuditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedAuditForecastNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: WeightedAuditForecast, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class WeightedAuditForecastEngine:
    """Runs the weighted audit forecast steps in order and keeps a trace of each."""

    steps: list[WeightedAuditForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedAuditForecast) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[WeightedAuditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_audit_forecast_engine() -> WeightedAuditForecastEngine:
    return WeightedAuditForecastEngine(
        steps=[NameWeightedAuditForecastAdjuster(factors={"east": 0.97, "online": 1.25, "north": 0.83}), MinimumWeightedAuditForecastAdjuster(minimum=16.0), TieredWeightedAuditForecastAdjuster(bounds=[9350.0, 9523.0], rates=[1.06, 0.95]), CapWeightedAuditForecastAdjuster(cap=36158.0), RoundingWeightedAuditForecastAdjuster(step=0.05), WeightedAuditForecastNullRatioOffsetAdjuster(weight=1.64)],
        trace=[],
        floor=2.5,
        ceiling=74179.5,
    )


@dataclass
class WeightedAuditForecastView:
    """How screens and exports show a weighted audit forecast."""

    code: str
    name: str
    quantity_text: str
    owner_id: str
    threshold_text: str
    null_ratio_text: str
    created_at_text: str
    window_days: str
    column: str
    status_label: str


def to_weighted_audit_forecast_view(item: WeightedAuditForecast) -> WeightedAuditForecastView:
    return WeightedAuditForecastView(
        code=item.code,
        name=item.name,
        quantity_text=str(item.quantity),
        owner_id=item.owner_id,
        threshold_text=format(item.threshold, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        created_at_text=str(item.created_at),
        window_days=str(item.window_days),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_audit_forecast_views(items: list[WeightedAuditForecast]) -> list[WeightedAuditForecastView]:
    views: list[WeightedAuditForecastView] = []
    for item in items:
        views.append(to_weighted_audit_forecast_view(item))
    return views


def sum_weighted_audit_forecast_view(view: WeightedAuditForecastView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_threshold = float(view.threshold_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_quantity) + parsed_threshold + parsed_null_ratio


def weighted_audit_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_weighted_audit_forecast_code(code: str) -> str:
    """Puts a weighted audit forecast code in its canonical WAF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAF-"):
        return clean
    return f"WAF-{clean.replace(' ', '-')}"


def weighted_audit_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
