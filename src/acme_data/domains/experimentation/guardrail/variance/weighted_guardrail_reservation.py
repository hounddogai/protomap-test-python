"""Weighted guardrail reservations: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_item.scheduled_metric_segment import (
    ScheduledMetricSegment,
    normalize_scheduled_metric_segment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class WeightedGuardrailReservationStatus(StrEnum):
    """Where a weighted guardrail reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedGuardrailReservation:
    """A weighted guardrail reservation as the guardrail team keeps it."""

    code: str
    label: str
    ceiling: float
    owner_id: str
    capacity: int
    version: int
    channel: str
    score: float
    cost: float
    status: WeightedGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailReservationStatus) -> bool:
        match self.status:
            case WeightedGuardrailReservationStatus.IDLE:
                return next_ == WeightedGuardrailReservationStatus.WARMING or next_ == WeightedGuardrailReservationStatus.STOPPED
            case WeightedGuardrailReservationStatus.WARMING:
                match next_:
                    case WeightedGuardrailReservationStatus.READY | WeightedGuardrailReservationStatus.DRAINING:
                        return True
                return False
            case WeightedGuardrailReservationStatus.READY:
                return next_ == WeightedGuardrailReservationStatus.DRAINING or next_ == WeightedGuardrailReservationStatus.STOPPED
            case WeightedGuardrailReservationStatus.DRAINING:
                return next_ == WeightedGuardrailReservationStatus.STOPPED
        return False

    def move_to(self, next_: WeightedGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.cost + self.score, 2)

    def copy(self) -> WeightedGuardrailReservation:
        return WeightedGuardrailReservation(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            owner_id=self.owner_id,
            capacity=self.capacity,
            version=self.version,
            channel=self.channel,
            score=self.score,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_guardrail_reservation(code: str, label: str) -> WeightedGuardrailReservation:
    """Starts a weighted guardrail reservation in status idle."""
    return WeightedGuardrailReservation(
        code=code,
        label=label,
        ceiling=0.0,
        owner_id="",
        capacity=0,
        version=0,
        channel="",
        score=0.0,
        cost=0.0,
        status=WeightedGuardrailReservationStatus.IDLE,
    )


class WeightedGuardrailReservationRule(Protocol):
    """A rule a weighted guardrail reservation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGuardrailReservation) -> list[str]: ...


@dataclass
class WeightedGuardrailReservationCapacityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGuardrailReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class WeightedGuardrailReservationRequiredOwnerIdRule:
    message: str

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailReservationRequiredChannelRule:
    message: str

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailReservationVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class WeightedGuardrailReservationRequiredCodeRule:
    message: str

    def check(self, item: WeightedGuardrailReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGuardrailReservationValidator:
    """Runs every rule of a weighted guardrail reservation."""

    rules: list[WeightedGuardrailReservationRule]

    def validate(self, item: WeightedGuardrailReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGuardrailReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGuardrailReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_guardrail_reservation_validator() -> WeightedGuardrailReservationValidator:
    return WeightedGuardrailReservationValidator(
        rules=[WeightedGuardrailReservationCapacityRangeRule(min=32, max=1000), WeightedGuardrailReservationAllowedCodeRule(allowed=["primary", "manual"]), WeightedGuardrailReservationRequiredOwnerIdRule(message="weighted guardrail reservation needs a value"), WeightedGuardrailReservationRequiredChannelRule(message="weighted guardrail reservation needs a value"), WeightedGuardrailReservationVersionRangeRule(min=80, max=1000), WeightedGuardrailReservationRequiredCodeRule(message="weighted guardrail reservation needs this field")],
    )


class WeightedGuardrailReservationStore(Protocol):
    """Keeps weighted guardrail reservations by code."""

    def find(self, code: str) -> WeightedGuardrailReservation | None: ...

    def save(self, item: WeightedGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailReservation]: ...


@dataclass
class MemoryWeightedGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailReservation) -> None:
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

    def list(self) -> list[WeightedGuardrailReservation]:
        out: list[WeightedGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_reservation_store() -> WeightedGuardrailReservationStore:
    return MemoryWeightedGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailReservationStore
    entries: dict[str, WeightedGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailReservation]:
        return self.inner.list()


def new_cached_weighted_guardrail_reservation_store(
    inner: MemoryWeightedGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailReservationStore:
    return CachedWeightedGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailReservationQuery:
    """Selects weighted guardrail reservations. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailReservation]) -> list[WeightedGuardrailReservation]:
        matched: list[WeightedGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_reservations(
    store: WeightedGuardrailReservationStore,
    query: WeightedGuardrailReservationQuery,
) -> list[WeightedGuardrailReservation]:
    return query.apply(store.list())


class WeightedGuardrailReservationAdjuster(Protocol):
    """One step of the weighted guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float: ...


@dataclass
class WeightedGuardrailReservationCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class ChannelWeightedGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedGuardrailReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedGuardrailReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedGuardrailReservationEngine:
    """Runs the weighted guardrail reservation steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedGuardrailReservation) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_guardrail_reservation_engine() -> WeightedGuardrailReservationEngine:
    return WeightedGuardrailReservationEngine(
        steps=[WeightedGuardrailReservationCapacityOffsetAdjuster(weight=1.8), ChannelWeightedGuardrailReservationAdjuster(factors={"west": 1.4}), CapWeightedGuardrailReservationAdjuster(cap=49633.0), MinimumWeightedGuardrailReservationAdjuster(minimum=14.2), TieredWeightedGuardrailReservationAdjuster(bounds=[2023.0, 7542.0, 8232.0, 8837.0], rates=[0.85, 1.01, 0.87, 0.88])],
        trace=[],
        floor=4.1,
        ceiling=22754.0,
    )


@dataclass
class WeightedGuardrailReservationService:
    """Moves weighted guardrail reservations through their life cycle and keeps a journal of what it did."""

    store: WeightedGuardrailReservationStore
    validator: WeightedGuardrailReservationValidator
    clock: Clock
    journal: list[str]
    engine: WeightedGuardrailReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedGuardrailReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedGuardrailReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted guardrail reservation {code} not found")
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


def new_weighted_guardrail_reservation_service(
    store: WeightedGuardrailReservationStore,
    clock: Clock,
) -> WeightedGuardrailReservationService:
    return WeightedGuardrailReservationService(
        store=store,
        validator=default_weighted_guardrail_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_guardrail_reservation_engine(),
    )


def normalize_weighted_guardrail_reservation_code(code: str) -> str:
    """Puts a weighted guardrail reservation code in its canonical WGR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WGR-"):
        return clean
    return f"WGR-{clean.replace(' ', '-')}"


def weighted_guardrail_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_metric_segments_for_reservation(items: list[ScheduledMetricSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_weighted_guardrail_reservations_from_segment(
    items: list[ScheduledMetricSegment],
) -> list[WeightedGuardrailReservation]:
    out: list[WeightedGuardrailReservation] = []
    for item in items:
        derived = new_weighted_guardrail_reservation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_weighted_guardrail_reservation(item: WeightedGuardrailReservation) -> str:
    return normalize_scheduled_metric_segment_code(item.code)
