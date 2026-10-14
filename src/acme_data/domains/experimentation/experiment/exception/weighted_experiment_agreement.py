"""Weighted experiment agreements: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedExperimentAgreementStatus(StrEnum):
    """Where a weighted experiment agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedExperimentAgreement:
    """The record of a weighted experiment agreement and its current status."""

    code: str
    name: str
    retries: int
    dataset_id: str
    cost: float
    status: WeightedExperimentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExperimentAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedExperimentAgreementStatus) -> bool:
        match self.status:
            case WeightedExperimentAgreementStatus.PLANNED:
                match next_:
                    case WeightedExperimentAgreementStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedExperimentAgreementStatus.SCHEDULED:
                match next_:
                    case WeightedExperimentAgreementStatus.COMPLETED:
                        return True
                return False
            case WeightedExperimentAgreementStatus.IN_PROGRESS:
                return next_ == WeightedExperimentAgreementStatus.COMPLETED
            case WeightedExperimentAgreementStatus.COMPLETED:
                match next_:
                    case WeightedExperimentAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExperimentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted experiment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted experiment agreement'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.retries) + self.cost, 2)

    def copy(self) -> WeightedExperimentAgreement:
        return WeightedExperimentAgreement(
            code=self.code,
            name=self.name,
            retries=self.retries,
            dataset_id=self.dataset_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_experiment_agreement(code: str, name: str) -> WeightedExperimentAgreement:
    """Starts a weighted experiment agreement in status planned."""
    return WeightedExperimentAgreement(
        code=code,
        name=name,
        retries=0,
        dataset_id="",
        cost=0.0,
        status=WeightedExperimentAgreementStatus.PLANNED,
    )


class WeightedExperimentAgreementStore(Protocol):
    """Keeps weighted experiment agreements by code."""

    def find(self, code: str) -> WeightedExperimentAgreement | None: ...

    def save(self, item: WeightedExperimentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExperimentAgreement]: ...


@dataclass
class MemoryWeightedExperimentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExperimentAgreement]
    order: list[str]

    def find(self, code: str) -> WeightedExperimentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExperimentAgreement) -> None:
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

    def list(self) -> list[WeightedExperimentAgreement]:
        out: list[WeightedExperimentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_experiment_agreement_store() -> WeightedExperimentAgreementStore:
    return MemoryWeightedExperimentAgreementStore(items={}, order=[])


@dataclass
class CachedWeightedExperimentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExperimentAgreementStore
    entries: dict[str, WeightedExperimentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExperimentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExperimentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExperimentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExperimentAgreement]:
        return self.inner.list()


def new_cached_weighted_experiment_agreement_store(
    inner: MemoryWeightedExperimentAgreementStore,
    ttl: int,
    clock: Clock,
) -> WeightedExperimentAgreementStore:
    return CachedWeightedExperimentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExperimentAgreementQuery:
    """Selects weighted experiment agreements. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExperimentAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExperimentAgreement]) -> list[WeightedExperimentAgreement]:
        matched: list[WeightedExperimentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_experiment_agreements(
    store: WeightedExperimentAgreementStore,
    query: WeightedExperimentAgreementQuery,
) -> list[WeightedExperimentAgreement]:
    return query.apply(store.list())


class WeightedExperimentAgreementFactor(Protocol):
    """One step of the weighted experiment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExperimentAgreement, value: float) -> float: ...


@dataclass
class TieredWeightedExperimentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedExperimentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedExperimentAgreementCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: WeightedExperimentAgreement, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingWeightedExperimentAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExperimentAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedExperimentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExperimentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedExperimentAgreementEngine:
    """Runs the weighted experiment agreement steps in order and keeps a trace of each."""

    steps: list[WeightedExperimentAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedExperimentAgreement) -> float:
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

    def evaluate_all(self, items: list[WeightedExperimentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_experiment_agreement_engine() -> WeightedExperimentAgreementEngine:
    return WeightedExperimentAgreementEngine(
        steps=[TieredWeightedExperimentAgreementAdjuster(bounds=[793.0, 795.0, 3418.0], rates=[0.81, 1.16, 0.83]), WeightedExperimentAgreementCostOffsetAdjuster(weight=1.54), RoundingWeightedExperimentAgreementAdjuster(step=0.5), MinimumWeightedExperimentAgreementAdjuster(minimum=49.7)],
        trace=[],
        floor=3.4,
        ceiling=33607.5,
    )


def weighted_experiment_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def weighted_experiment_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_experiment_agreement(score: float) -> str:
    """Names the band a weighted experiment agreement score falls in."""
    if score < 35.5:
        return "high"
    if score < 75.8:
        return "low"
    if score < 80.8:
        return "minimal"
    return "elevated"
