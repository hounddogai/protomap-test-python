"""Tiered partition plan forecasts: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_checkpoint.capped_consumer_lag_window import (
    CappedConsumerLagWindow,
    capped_consumer_lag_window_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredPartitionPlanForecastStatus(StrEnum):
    """Where a tiered partition plan forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredPartitionPlanForecast:
    """The record of a tiered partition plan forecast and its current status."""

    code: str
    name: str
    row_count: int
    freshness_hours: int
    capacity: int
    tags: list[str]
    ends_at: int
    pinned: bool
    floor_value: float
    owner_team: str
    updated_at: int
    status: TieredPartitionPlanForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPartitionPlanForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredPartitionPlanForecastStatus) -> bool:
        match self.status:
            case TieredPartitionPlanForecastStatus.IDLE:
                match next_:
                    case TieredPartitionPlanForecastStatus.READY | TieredPartitionPlanForecastStatus.DRAINING:
                        return True
                return False
            case TieredPartitionPlanForecastStatus.WARMING:
                match next_:
                    case TieredPartitionPlanForecastStatus.DRAINING | TieredPartitionPlanForecastStatus.STOPPED:
                        return True
                return False
            case TieredPartitionPlanForecastStatus.READY:
                return next_ == TieredPartitionPlanForecastStatus.STOPPED
            case TieredPartitionPlanForecastStatus.DRAINING:
                return next_ == TieredPartitionPlanForecastStatus.STOPPED
        return False

    def move_to(self, next_: TieredPartitionPlanForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered partition plan forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered partition plan forecast'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.floor_value * float(self.row_count), 2)

    def copy(self) -> TieredPartitionPlanForecast:
        return TieredPartitionPlanForecast(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            capacity=self.capacity,
            tags=self.tags,
            ends_at=self.ends_at,
            pinned=self.pinned,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_partition_plan_forecast(code: str, name: str) -> TieredPartitionPlanForecast:
    """Starts a tiered partition plan forecast in status idle."""
    return TieredPartitionPlanForecast(
        code=code,
        name=name,
        row_count=0,
        freshness_hours=0,
        capacity=0,
        tags=[],
        ends_at=0,
        pinned=False,
        floor_value=0.0,
        owner_team="",
        updated_at=0,
        status=TieredPartitionPlanForecastStatus.IDLE,
    )


class TieredPartitionPlanForecastRule(Protocol):
    """A rule a tiered partition plan forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredPartitionPlanForecast) -> list[str]: ...


@dataclass
class TieredPartitionPlanForecastEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredPartitionPlanForecast) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredPartitionPlanForecastRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredPartitionPlanForecast) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPartitionPlanForecastOwnerTeamLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanForecast) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanForecastNameLengthRule:
    max_length: int

    def check(self, item: TieredPartitionPlanForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPartitionPlanForecastCapacityRangeRule:
    min: int
    max: int

    def check(self, item: TieredPartitionPlanForecast) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredPartitionPlanForecastValidator:
    """Runs every rule of a tiered partition plan forecast."""

    rules: list[TieredPartitionPlanForecastRule]

    def validate(self, item: TieredPartitionPlanForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPartitionPlanForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPartitionPlanForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_partition_plan_forecast_validator() -> TieredPartitionPlanForecastValidator:
    return TieredPartitionPlanForecastValidator(
        rules=[TieredPartitionPlanForecastEndsAtRangeRule(min=64, max=86400), TieredPartitionPlanForecastRequiredOwnerTeamRule(message="tiered partition plan forecast needs an entry"), TieredPartitionPlanForecastOwnerTeamLengthRule(max_length=255), TieredPartitionPlanForecastNameLengthRule(max_length=32), TieredPartitionPlanForecastCapacityRangeRule(min=32, max=255)],
    )


class TieredPartitionPlanForecastStore(Protocol):
    """Keeps tiered partition plan forecasts by code."""

    def find(self, code: str) -> TieredPartitionPlanForecast | None: ...

    def save(self, item: TieredPartitionPlanForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPartitionPlanForecast]: ...


@dataclass
class MemoryTieredPartitionPlanForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPartitionPlanForecast]
    order: list[str]

    def find(self, code: str) -> TieredPartitionPlanForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPartitionPlanForecast) -> None:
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

    def list(self) -> list[TieredPartitionPlanForecast]:
        out: list[TieredPartitionPlanForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_partition_plan_forecast_store() -> TieredPartitionPlanForecastStore:
    return MemoryTieredPartitionPlanForecastStore(items={}, order=[])


@dataclass
class CachedTieredPartitionPlanForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPartitionPlanForecastStore
    entries: dict[str, TieredPartitionPlanForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPartitionPlanForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPartitionPlanForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPartitionPlanForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPartitionPlanForecast]:
        return self.inner.list()


def new_cached_tiered_partition_plan_forecast_store(
    inner: MemoryTieredPartitionPlanForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredPartitionPlanForecastStore:
    return CachedTieredPartitionPlanForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPartitionPlanForecastQuery:
    """Selects tiered partition plan forecasts. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPartitionPlanForecast) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPartitionPlanForecast]) -> list[TieredPartitionPlanForecast]:
        matched: list[TieredPartitionPlanForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_partition_plan_forecasts(
    store: TieredPartitionPlanForecastStore,
    query: TieredPartitionPlanForecastQuery,
) -> list[TieredPartitionPlanForecast]:
    return query.apply(store.list())


class TieredPartitionPlanForecastStep(Protocol):
    """One step of the tiered partition plan forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredPartitionPlanForecast, value: float) -> float: ...


@dataclass
class TieredTieredPartitionPlanForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredPartitionPlanForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredPartitionPlanForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredPartitionPlanForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredPartitionPlanForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredPartitionPlanForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanForecastEngine:
    """Runs the tiered partition plan forecast steps in order and keeps a trace of each."""

    steps: list[TieredPartitionPlanForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredPartitionPlanForecast) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[TieredPartitionPlanForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_partition_plan_forecast_engine() -> TieredPartitionPlanForecastEngine:
    return TieredPartitionPlanForecastEngine(
        steps=[TieredTieredPartitionPlanForecastAdjuster(bounds=[602.0, 3823.0, 5915.0], rates=[1.09, 0.81, 0.96]), RoundingTieredPartitionPlanForecastAdjuster(step=0.25), MinimumTieredPartitionPlanForecastAdjuster(minimum=18.4)],
        trace=[],
        floor=3.2,
        ceiling=33701.9,
    )


@dataclass
class TieredPartitionPlanForecastView:
    """How screens and exports show a tiered partition plan forecast."""

    code_text: str
    name: str
    row_count: str
    freshness_hours: str
    capacity: str
    ends_at: str
    pinned: str
    floor_value: str
    owner_team_text: str
    updated_at_text: str
    status_label: str


def to_tiered_partition_plan_forecast_view(item: TieredPartitionPlanForecast) -> TieredPartitionPlanForecastView:
    return TieredPartitionPlanForecastView(
        code_text=truncate(item.code, 40),
        name=item.name,
        row_count=str(item.row_count),
        freshness_hours=str(item.freshness_hours),
        capacity=str(item.capacity),
        ends_at=str(item.ends_at),
        pinned=f"{item.pinned}",
        floor_value=format(item.floor_value, ".2f"),
        owner_team_text=item.owner_team,
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_partition_plan_forecast_views(
    items: list[TieredPartitionPlanForecast],
) -> list[TieredPartitionPlanForecastView]:
    views: list[TieredPartitionPlanForecastView] = []
    for item in items:
        views.append(to_tiered_partition_plan_forecast_view(item))
    return views


def sum_tiered_partition_plan_forecast_view(view: TieredPartitionPlanForecastView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_capacity = int(view.capacity)
    return float(parsed_row_count) + float(parsed_freshness_hours) + float(parsed_capacity)


@dataclass
class TieredPartitionPlanForecastWorkflow:
    """Moves tiered partition plan forecasts through their life cycle and keeps a journal of what it did."""

    store: TieredPartitionPlanForecastStore
    validator: TieredPartitionPlanForecastValidator
    clock: Clock
    journal: list[str]
    engine: TieredPartitionPlanForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredPartitionPlanForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredPartitionPlanForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered partition plan forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_partition_plan_forecast_workflow(
    store: TieredPartitionPlanForecastStore,
    clock: Clock,
) -> TieredPartitionPlanForecastWorkflow:
    return TieredPartitionPlanForecastWorkflow(
        store=store,
        validator=default_tiered_partition_plan_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_partition_plan_forecast_engine(),
    )


def classify_tiered_partition_plan_forecast(score: float) -> str:
    """Names the band a tiered partition plan forecast score falls in."""
    if score < 8.1:
        return "medium"
    if score < 18.0:
        return "elevated"
    if score < 70.7:
        return "low"
    if score < 81.8:
        return "critical"
    return "high"


def probe_tiered_partition_plan_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-partition-plan-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_partition_plan_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_capped_consumer_lag_windows_for_forecast(items: list[CappedConsumerLagWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_partition_plan_forecasts_from_window(
    items: list[CappedConsumerLagWindow],
) -> list[TieredPartitionPlanForecast]:
    out: list[TieredPartitionPlanForecast] = []
    for item in items:
        derived = new_tiered_partition_plan_forecast(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_tiered_partition_plan_forecast(item: TieredPartitionPlanForecast) -> float:
    return capped_consumer_lag_window_weight(7, True)
