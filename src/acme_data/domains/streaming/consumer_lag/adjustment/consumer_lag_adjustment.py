"""Consumer lag adjustments: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.profile.partition_plan_cycle import PartitionPlanCycle
from acme_data.domains.streaming.partition_plan.profile.scheduled_partition_plan_profile import (
    normalize_scheduled_partition_plan_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsumerLagAdjustmentStatus(StrEnum):
    """Where a consumer lag adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsumerLagAdjustment:
    """A consumer lag adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    updated_at: int
    active: bool
    category: str
    weight: float
    checksum: str
    status: ConsumerLagAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagAdjustmentStatus) -> bool:
        match self.status:
            case ConsumerLagAdjustmentStatus.CREATED:
                match next_:
                    case ConsumerLagAdjustmentStatus.VALIDATED | ConsumerLagAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case ConsumerLagAdjustmentStatus.VALIDATED:
                return next_ == ConsumerLagAdjustmentStatus.PUBLISHED or next_ == ConsumerLagAdjustmentStatus.RETIRED
            case ConsumerLagAdjustmentStatus.PUBLISHED:
                match next_:
                    case ConsumerLagAdjustmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'consumer lag adjustment'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.updated_at) + self.weight, 2)

    def copy(self) -> ConsumerLagAdjustment:
        return ConsumerLagAdjustment(
            code=self.code,
            name=self.name,
            visible=self.visible,
            updated_at=self.updated_at,
            active=self.active,
            category=self.category,
            weight=self.weight,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_adjustment(code: str, name: str) -> ConsumerLagAdjustment:
    """Starts a consumer lag adjustment in status created."""
    return ConsumerLagAdjustment(
        code=code,
        name=name,
        visible=False,
        updated_at=0,
        active=False,
        category="",
        weight=0.0,
        checksum="",
        status=ConsumerLagAdjustmentStatus.CREATED,
    )


class ConsumerLagAdjustmentRule(Protocol):
    """A rule a consumer lag adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagAdjustment) -> list[str]: ...


@dataclass
class ConsumerLagAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAdjustmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagAdjustment) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagAdjustmentRequiredChecksumRule:
    message: str

    def check(self, item: ConsumerLagAdjustment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAdjustmentValidator:
    """Runs every rule of a consumer lag adjustment."""

    rules: list[ConsumerLagAdjustmentRule]

    def validate(self, item: ConsumerLagAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_adjustment_validator() -> ConsumerLagAdjustmentValidator:
    return ConsumerLagAdjustmentValidator(
        rules=[ConsumerLagAdjustmentRequiredCodeRule(message="consumer lag adjustment needs an entry"), ConsumerLagAdjustmentUpdatedAtRangeRule(min=32, max=120), ConsumerLagAdjustmentRequiredChecksumRule(message="consumer lag adjustment needs this field")],
    )


class ConsumerLagAdjustmentStore(Protocol):
    """Keeps consumer lag adjustments by code."""

    def find(self, code: str) -> ConsumerLagAdjustment | None: ...

    def save(self, item: ConsumerLagAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagAdjustment]: ...


@dataclass
class MemoryConsumerLagAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagAdjustment]
    order: list[str]

    def find(self, code: str) -> ConsumerLagAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagAdjustment) -> None:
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

    def list(self) -> list[ConsumerLagAdjustment]:
        out: list[ConsumerLagAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_adjustment_store() -> ConsumerLagAdjustmentStore:
    return MemoryConsumerLagAdjustmentStore(items={}, order=[])


@dataclass
class CachedConsumerLagAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagAdjustmentStore
    entries: dict[str, ConsumerLagAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagAdjustment]:
        return self.inner.list()


def new_cached_consumer_lag_adjustment_store(
    inner: MemoryConsumerLagAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagAdjustmentStore:
    return CachedConsumerLagAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagAdjustmentQuery:
    """Selects consumer lag adjustments. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagAdjustment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagAdjustment]) -> list[ConsumerLagAdjustment]:
        matched: list[ConsumerLagAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_adjustments(
    store: ConsumerLagAdjustmentStore,
    query: ConsumerLagAdjustmentQuery,
) -> list[ConsumerLagAdjustment]:
    return query.apply(store.list())


class ConsumerLagAdjustmentFactor(Protocol):
    """One step of the consumer lag adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagAdjustment, value: float) -> float: ...


@dataclass
class TieredConsumerLagAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagAdjustmentWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ConsumerLagAdjustment, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CapConsumerLagAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsumerLagAdjustmentEngine:
    """Runs the consumer lag adjustment steps in order and keeps a trace of each."""

    steps: list[ConsumerLagAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagAdjustment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ConsumerLagAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_adjustment_engine() -> ConsumerLagAdjustmentEngine:
    return ConsumerLagAdjustmentEngine(
        steps=[TieredConsumerLagAdjustmentAdjuster(bounds=[2314.0, 4955.0], rates=[0.96, 1.07]), ConsumerLagAdjustmentWeightOffsetAdjuster(weight=0.36), CapConsumerLagAdjustmentAdjuster(cap=18735.0)],
        trace=[],
        floor=2.1,
        ceiling=10072.9,
    )


@dataclass
class ConsumerLagAdjustmentDesk:
    """Moves consumer lag adjustments through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagAdjustmentStore
    validator: ConsumerLagAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag adjustment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consumer_lag_adjustment_desk(store: ConsumerLagAdjustmentStore, clock: Clock) -> ConsumerLagAdjustmentDesk:
    return ConsumerLagAdjustmentDesk(
        store=store,
        validator=default_consumer_lag_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_adjustment_engine(),
    )


def normalize_consumer_lag_adjustment_code(code: str) -> str:
    """Puts a consumer lag adjustment code in its canonical CLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLA-"):
        return clean
    return f"CLA-{clean.replace(' ', '-')}"


def consumer_lag_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_consumer_lag_adjustment(score: float) -> str:
    """Names the band a consumer lag adjustment score falls in."""
    if score < 8.2:
        return "minimal"
    if score < 9.2:
        return "critical"
    if score < 60.8:
        return "watch"
    if score < 68.8:
        return "high"
    return "low"


def probe_consumer_lag_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_partition_plan_cycles_for_adjustment(items: list[PartitionPlanCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_consumer_lag_adjustments_from_cycle(items: list[PartitionPlanCycle]) -> list[ConsumerLagAdjustment]:
    out: list[ConsumerLagAdjustment] = []
    for item in items:
        derived = new_consumer_lag_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_consumer_lag_adjustment(item: ConsumerLagAdjustment) -> str:
    return normalize_scheduled_partition_plan_profile_code(item.code)
