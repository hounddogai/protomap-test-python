"""Consumer lag cycles: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.forecast.partition_plan_audit import partition_plan_audit_weight
from acme_data.domains.streaming.partition_plan.forecast.primary_partition_plan_forecast import (
    PrimaryPartitionPlanForecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ConsumerLagCycleStatus(StrEnum):
    """Where a consumer lag cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagCycle:
    """A consumer lag cycle as the consumer lag team keeps it."""

    code: str
    label: str
    description: str
    duration_minutes: int
    name: str
    floor_value: float
    status: ConsumerLagCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagCycleStatus) -> bool:
        match self.status:
            case ConsumerLagCycleStatus.DRAFT:
                match next_:
                    case ConsumerLagCycleStatus.PENDING | ConsumerLagCycleStatus.CLOSED:
                        return True
                return False
            case ConsumerLagCycleStatus.PENDING:
                return next_ == ConsumerLagCycleStatus.ACTIVE or next_ == ConsumerLagCycleStatus.CLOSED
            case ConsumerLagCycleStatus.ACTIVE:
                return next_ == ConsumerLagCycleStatus.SUSPENDED or next_ == ConsumerLagCycleStatus.CLOSED
            case ConsumerLagCycleStatus.SUSPENDED:
                return next_ == ConsumerLagCycleStatus.CLOSED
        return False

    def move_to(self, next_: ConsumerLagCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consumer lag cycle'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.duration_minutes) * self.floor_value, 2)

    def copy(self) -> ConsumerLagCycle:
        return ConsumerLagCycle(
            code=self.code,
            label=self.label,
            description=self.description,
            duration_minutes=self.duration_minutes,
            name=self.name,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_cycle(code: str, label: str) -> ConsumerLagCycle:
    """Starts a consumer lag cycle in status draft."""
    return ConsumerLagCycle(
        code=code,
        label=label,
        description="",
        duration_minutes=0,
        name="",
        floor_value=0.0,
        status=ConsumerLagCycleStatus.DRAFT,
    )


class ConsumerLagCycleRule(Protocol):
    """A rule a consumer lag cycle must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagCycle) -> list[str]: ...


@dataclass
class ConsumerLagCycleRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ConsumerLagCycleLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagCycleValidator:
    """Runs every rule of a consumer lag cycle."""

    rules: list[ConsumerLagCycleRule]

    def validate(self, item: ConsumerLagCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_cycle_validator() -> ConsumerLagCycleValidator:
    return ConsumerLagCycleValidator(
        rules=[ConsumerLagCycleRequiredLabelRule(message="consumer lag cycle needs this field"), ConsumerLagCycleAllowedCodeRule(allowed=["default"]), ConsumerLagCycleLabelLengthRule(max_length=32)],
    )


class ConsumerLagCycleStore(Protocol):
    """Keeps consumer lag cycles by code."""

    def find(self, code: str) -> ConsumerLagCycle | None: ...

    def save(self, item: ConsumerLagCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagCycle]: ...


@dataclass
class MemoryConsumerLagCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagCycle]
    order: list[str]

    def find(self, code: str) -> ConsumerLagCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagCycle) -> None:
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

    def list(self) -> list[ConsumerLagCycle]:
        out: list[ConsumerLagCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_cycle_store() -> ConsumerLagCycleStore:
    return MemoryConsumerLagCycleStore(items={}, order=[])


@dataclass
class CachedConsumerLagCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagCycleStore
    entries: dict[str, ConsumerLagCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagCycle]:
        return self.inner.list()


def new_cached_consumer_lag_cycle_store(
    inner: MemoryConsumerLagCycleStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagCycleStore:
    return CachedConsumerLagCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagCycleQuery:
    """Selects consumer lag cycles. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagCycle]) -> list[ConsumerLagCycle]:
        matched: list[ConsumerLagCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_cycles(store: ConsumerLagCycleStore, query: ConsumerLagCycleQuery) -> list[ConsumerLagCycle]:
    return query.apply(store.list())


class ConsumerLagCycleFactor(Protocol):
    """One step of the consumer lag cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagCycle, value: float) -> float: ...


@dataclass
class MinimumConsumerLagCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConsumerLagCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagCycleDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ConsumerLagCycle, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class LabelConsumerLagCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConsumerLagCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagCycleEngine:
    """Runs the consumer lag cycle steps in order and keeps a trace of each."""

    steps: list[ConsumerLagCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagCycle) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_cycle_engine() -> ConsumerLagCycleEngine:
    return ConsumerLagCycleEngine(
        steps=[MinimumConsumerLagCycleAdjuster(minimum=6.7), TieredConsumerLagCycleAdjuster(bounds=[7525.0, 8334.0, 9842.0, 9984.0], rates=[1.06, 1.17, 0.92, 0.89]), ConsumerLagCycleDurationMinutesOffsetAdjuster(weight=1.1), LabelConsumerLagCycleAdjuster(factors={"south": 1.09, "east": 0.98})],
        trace=[],
        floor=2.8,
        ceiling=16427.1,
    )


@dataclass
class ConsumerLagCycleView:
    """How screens and exports show a consumer lag cycle."""

    code: str
    label: str
    description_text: str
    duration_minutes: str
    name_text: str
    floor_value: str
    status_label: str


def to_consumer_lag_cycle_view(item: ConsumerLagCycle) -> ConsumerLagCycleView:
    return ConsumerLagCycleView(
        code=truncate(item.code, 80),
        label=item.label,
        description_text=item.description,
        duration_minutes=str(item.duration_minutes),
        name_text=item.name,
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_cycle_views(items: list[ConsumerLagCycle]) -> list[ConsumerLagCycleView]:
    views: list[ConsumerLagCycleView] = []
    for item in items:
        views.append(to_consumer_lag_cycle_view(item))
    return views


def sum_consumer_lag_cycle_view(view: ConsumerLagCycleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_duration_minutes) + parsed_floor_value


@dataclass
class ConsumerLagCycleManager:
    """Moves consumer lag cycles through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagCycleStore
    validator: ConsumerLagCycleValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_consumer_lag_cycle_manager(store: ConsumerLagCycleStore, clock: Clock) -> ConsumerLagCycleManager:
    return ConsumerLagCycleManager(
        store=store,
        validator=default_consumer_lag_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_cycle_engine(),
    )


def classify_consumer_lag_cycle(score: float) -> str:
    """Names the band a consumer lag cycle score falls in."""
    if score < 43.4:
        return "high"
    if score < 90.2:
        return "elevated"
    return "minimal"


def consumer_lag_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_primary_partition_plan_forecasts_for_cycle(
    items: list[PrimaryPartitionPlanForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_consumer_lag_cycles_from_forecast(items: list[PrimaryPartitionPlanForecast]) -> list[ConsumerLagCycle]:
    out: list[ConsumerLagCycle] = []
    for item in items:
        derived = new_consumer_lag_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_consumer_lag_cycle(item: ConsumerLagCycle) -> float:
    return partition_plan_audit_weight(9, True)
