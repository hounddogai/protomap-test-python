"""Fallback idle cluster forecasts: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.score.storage_tier_request import StorageTierRequest
from acme_data.domains.costops.storage_tier.score.strict_storage_tier_forecast import (
    strict_storage_tier_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class FallbackIdleClusterForecastStatus(StrEnum):
    """Where a fallback idle cluster forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackIdleClusterForecast:
    """A fallback idle cluster forecast as the idle cluster team keeps it."""

    code: str
    title: str
    model_id: str
    tags: list[str]
    unit: str
    description: str
    duration_minutes: int
    name: str
    phone: str
    budget: float
    archived: bool
    status: FallbackIdleClusterForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIdleClusterForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackIdleClusterForecastStatus) -> bool:
        match self.status:
            case FallbackIdleClusterForecastStatus.OPEN:
                return next_ == FallbackIdleClusterForecastStatus.IN_REVIEW
            case FallbackIdleClusterForecastStatus.IN_REVIEW:
                match next_:
                    case FallbackIdleClusterForecastStatus.REOPENED | FallbackIdleClusterForecastStatus.ARCHIVED:
                        return True
                return False
            case FallbackIdleClusterForecastStatus.RESOLVED:
                return next_ == FallbackIdleClusterForecastStatus.REOPENED or next_ == FallbackIdleClusterForecastStatus.ARCHIVED
            case FallbackIdleClusterForecastStatus.REOPENED:
                return next_ == FallbackIdleClusterForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: FallbackIdleClusterForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback idle cluster forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback idle cluster forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) - self.budget, 2)

    def copy(self) -> FallbackIdleClusterForecast:
        return FallbackIdleClusterForecast(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            tags=self.tags,
            unit=self.unit,
            description=self.description,
            duration_minutes=self.duration_minutes,
            name=self.name,
            phone=self.phone,
            budget=self.budget,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_idle_cluster_forecast(code: str, title: str) -> FallbackIdleClusterForecast:
    """Starts a fallback idle cluster forecast in status open."""
    return FallbackIdleClusterForecast(
        code=code,
        title=title,
        model_id="",
        tags=[],
        unit="",
        description="",
        duration_minutes=0,
        name="",
        phone="",
        budget=0.0,
        archived=False,
        status=FallbackIdleClusterForecastStatus.OPEN,
    )


class FallbackIdleClusterForecastRule(Protocol):
    """A rule a fallback idle cluster forecast must pass. Check returns its problems, or none."""

    def check(self, item: FallbackIdleClusterForecast) -> list[str]: ...


@dataclass
class FallbackIdleClusterForecastTitleLengthRule:
    max_length: int

    def check(self, item: FallbackIdleClusterForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIdleClusterForecastCodeLengthRule:
    max_length: int

    def check(self, item: FallbackIdleClusterForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIdleClusterForecastDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIdleClusterForecast) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class FallbackIdleClusterForecastValidator:
    """Runs every rule of a fallback idle cluster forecast."""

    rules: list[FallbackIdleClusterForecastRule]

    def validate(self, item: FallbackIdleClusterForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackIdleClusterForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackIdleClusterForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_idle_cluster_forecast_validator() -> FallbackIdleClusterForecastValidator:
    return FallbackIdleClusterForecastValidator(
        rules=[FallbackIdleClusterForecastTitleLengthRule(max_length=32), FallbackIdleClusterForecastCodeLengthRule(max_length=255), FallbackIdleClusterForecastDurationMinutesRangeRule(min=64, max=64)],
    )


class FallbackIdleClusterForecastStore(Protocol):
    """Keeps fallback idle cluster forecasts by code."""

    def find(self, code: str) -> FallbackIdleClusterForecast | None: ...

    def save(self, item: FallbackIdleClusterForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackIdleClusterForecast]: ...


@dataclass
class MemoryFallbackIdleClusterForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackIdleClusterForecast]
    order: list[str]

    def find(self, code: str) -> FallbackIdleClusterForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackIdleClusterForecast) -> None:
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

    def list(self) -> list[FallbackIdleClusterForecast]:
        out: list[FallbackIdleClusterForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_idle_cluster_forecast_store() -> FallbackIdleClusterForecastStore:
    return MemoryFallbackIdleClusterForecastStore(items={}, order=[])


@dataclass
class CachedFallbackIdleClusterForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackIdleClusterForecastStore
    entries: dict[str, FallbackIdleClusterForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackIdleClusterForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackIdleClusterForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackIdleClusterForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackIdleClusterForecast]:
        return self.inner.list()


def new_cached_fallback_idle_cluster_forecast_store(
    inner: MemoryFallbackIdleClusterForecastStore,
    ttl: int,
    clock: Clock,
) -> FallbackIdleClusterForecastStore:
    return CachedFallbackIdleClusterForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackIdleClusterForecastQuery:
    """Selects fallback idle cluster forecasts. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackIdleClusterForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackIdleClusterForecast]) -> list[FallbackIdleClusterForecast]:
        matched: list[FallbackIdleClusterForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_idle_cluster_forecasts(
    store: FallbackIdleClusterForecastStore,
    query: FallbackIdleClusterForecastQuery,
) -> list[FallbackIdleClusterForecast]:
    return query.apply(store.list())


class FallbackIdleClusterForecastModifier(Protocol):
    """One step of the fallback idle cluster forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float: ...


@dataclass
class MinimumFallbackIdleClusterForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackIdleClusterForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitFallbackIdleClusterForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackIdleClusterForecastBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PercentFallbackIdleClusterForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackIdleClusterForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackIdleClusterForecastEngine:
    """Runs the fallback idle cluster forecast steps in order and keeps a trace of each."""

    steps: list[FallbackIdleClusterForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackIdleClusterForecast) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[FallbackIdleClusterForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_idle_cluster_forecast_engine() -> FallbackIdleClusterForecastEngine:
    return FallbackIdleClusterForecastEngine(
        steps=[MinimumFallbackIdleClusterForecastAdjuster(minimum=20.7), CapFallbackIdleClusterForecastAdjuster(cap=9893.0), UnitFallbackIdleClusterForecastAdjuster(factors={"retail": 1.04, "south": 1.29}), FallbackIdleClusterForecastBudgetOffsetAdjuster(weight=1.77), PercentFallbackIdleClusterForecastAdjuster(percent=-6.0)],
        trace=[],
        floor=5.0,
        ceiling=52329.1,
    )


@dataclass
class FallbackIdleClusterForecastView:
    """How screens and exports show a fallback idle cluster forecast."""

    code: str
    title: str
    model_id: str
    unit: str
    description_text: str
    duration_minutes_text: str
    name: str
    phone: str
    budget: str
    archived_text: str
    status_label: str


def to_fallback_idle_cluster_forecast_view(item: FallbackIdleClusterForecast) -> FallbackIdleClusterForecastView:
    return FallbackIdleClusterForecastView(
        code=item.code,
        title=truncate(item.title, 80),
        model_id=truncate(item.model_id, 64),
        unit=truncate(item.unit, 40),
        description_text=item.description,
        duration_minutes_text=str(item.duration_minutes),
        name=item.name,
        phone=truncate(item.phone, 120),
        budget=format(item.budget, ".2f"),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_idle_cluster_forecast_views(
    items: list[FallbackIdleClusterForecast],
) -> list[FallbackIdleClusterForecastView]:
    views: list[FallbackIdleClusterForecastView] = []
    for item in items:
        views.append(to_fallback_idle_cluster_forecast_view(item))
    return views


def sum_fallback_idle_cluster_forecast_view(view: FallbackIdleClusterForecastView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_budget = float(view.budget)
    return float(parsed_duration_minutes) + parsed_budget


@dataclass
class FallbackIdleClusterForecastService:
    """Moves fallback idle cluster forecasts through their life cycle and keeps a journal of what it did."""

    store: FallbackIdleClusterForecastStore
    validator: FallbackIdleClusterForecastValidator
    clock: Clock
    journal: list[str]
    engine: FallbackIdleClusterForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback idle cluster forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackIdleClusterForecastStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback idle cluster forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackIdleClusterForecastStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback idle cluster forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_idle_cluster_forecast_service(
    store: FallbackIdleClusterForecastStore,
    clock: Clock,
) -> FallbackIdleClusterForecastService:
    return FallbackIdleClusterForecastService(
        store=store,
        validator=default_fallback_idle_cluster_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_idle_cluster_forecast_engine(),
    )


def fallback_idle_cluster_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_idle_cluster_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32507.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32507.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_idle_cluster_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_fallback_idle_cluster_forecast_code(code: str) -> str:
    """Puts a fallback idle cluster forecast code in its canonical FICF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FICF-"):
        return clean
    return f"FICF-{clean.replace(' ', '-')}"


def summarize_storage_tier_requests_for_forecast(items: list[StorageTierRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_idle_cluster_forecasts_from_request(
    items: list[StorageTierRequest],
) -> list[FallbackIdleClusterForecast]:
    out: list[FallbackIdleClusterForecast] = []
    for item in items:
        derived = new_fallback_idle_cluster_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_fallback_idle_cluster_forecast(item: FallbackIdleClusterForecast) -> float:
    return strict_storage_tier_forecast_weight(7, True)
