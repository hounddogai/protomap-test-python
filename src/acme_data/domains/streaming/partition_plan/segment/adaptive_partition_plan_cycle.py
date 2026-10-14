"""Adaptive partition plan cycles: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.manifests.seasonal_replay_manifest import (
    SeasonalReplayManifest,
    seasonal_replay_manifest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class AdaptivePartitionPlanCycleStatus(StrEnum):
    """Where a adaptive partition plan cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptivePartitionPlanCycle:
    """The record of a adaptive partition plan cycle and its current status."""

    code: str
    label: str
    weight: float
    capacity: int
    owner_id: str
    status: AdaptivePartitionPlanCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePartitionPlanCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptivePartitionPlanCycleStatus) -> bool:
        match self.status:
            case AdaptivePartitionPlanCycleStatus.CREATED:
                return next_ == AdaptivePartitionPlanCycleStatus.VALIDATED or next_ == AdaptivePartitionPlanCycleStatus.RETIRED
            case AdaptivePartitionPlanCycleStatus.VALIDATED:
                return next_ == AdaptivePartitionPlanCycleStatus.PUBLISHED or next_ == AdaptivePartitionPlanCycleStatus.RETIRED
            case AdaptivePartitionPlanCycleStatus.PUBLISHED:
                match next_:
                    case AdaptivePartitionPlanCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptivePartitionPlanCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive partition plan cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(self.weight - float(self.capacity), 2)

    def copy(self) -> AdaptivePartitionPlanCycle:
        return AdaptivePartitionPlanCycle(
            code=self.code,
            label=self.label,
            weight=self.weight,
            capacity=self.capacity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_partition_plan_cycle(code: str, label: str) -> AdaptivePartitionPlanCycle:
    """Starts a adaptive partition plan cycle in status created."""
    return AdaptivePartitionPlanCycle(
        code=code,
        label=label,
        weight=0.0,
        capacity=0,
        owner_id="",
        status=AdaptivePartitionPlanCycleStatus.CREATED,
    )


class AdaptivePartitionPlanCycleRule(Protocol):
    """A rule a adaptive partition plan cycle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePartitionPlanCycle) -> list[str]: ...


@dataclass
class AdaptivePartitionPlanCycleRequiredCodeRule:
    message: str

    def check(self, item: AdaptivePartitionPlanCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanCycleAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: AdaptivePartitionPlanCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is inconsistent"]
        return []


@dataclass
class AdaptivePartitionPlanCycleLabelLengthRule:
    max_length: int

    def check(self, item: AdaptivePartitionPlanCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePartitionPlanCycleValidator:
    """Runs every rule of a adaptive partition plan cycle."""

    rules: list[AdaptivePartitionPlanCycleRule]

    def validate(self, item: AdaptivePartitionPlanCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptivePartitionPlanCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePartitionPlanCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_partition_plan_cycle_validator() -> AdaptivePartitionPlanCycleValidator:
    return AdaptivePartitionPlanCycleValidator(
        rules=[AdaptivePartitionPlanCycleRequiredCodeRule(message="adaptive partition plan cycle needs a value"), AdaptivePartitionPlanCycleAllowedOwnerIdRule(allowed=[]), AdaptivePartitionPlanCycleLabelLengthRule(max_length=255)],
    )


class AdaptivePartitionPlanCycleStore(Protocol):
    """Keeps adaptive partition plan cycles by code."""

    def find(self, code: str) -> AdaptivePartitionPlanCycle | None: ...

    def save(self, item: AdaptivePartitionPlanCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptivePartitionPlanCycle]: ...


@dataclass
class MemoryAdaptivePartitionPlanCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptivePartitionPlanCycle]
    order: list[str]

    def find(self, code: str) -> AdaptivePartitionPlanCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptivePartitionPlanCycle) -> None:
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

    def list(self) -> list[AdaptivePartitionPlanCycle]:
        out: list[AdaptivePartitionPlanCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_partition_plan_cycle_store() -> AdaptivePartitionPlanCycleStore:
    return MemoryAdaptivePartitionPlanCycleStore(items={}, order=[])


@dataclass
class CachedAdaptivePartitionPlanCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptivePartitionPlanCycleStore
    entries: dict[str, AdaptivePartitionPlanCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptivePartitionPlanCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptivePartitionPlanCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptivePartitionPlanCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptivePartitionPlanCycle]:
        return self.inner.list()


def new_cached_adaptive_partition_plan_cycle_store(
    inner: MemoryAdaptivePartitionPlanCycleStore,
    ttl: int,
    clock: Clock,
) -> AdaptivePartitionPlanCycleStore:
    return CachedAdaptivePartitionPlanCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptivePartitionPlanCycleQuery:
    """Selects adaptive partition plan cycles. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptivePartitionPlanCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptivePartitionPlanCycle]) -> list[AdaptivePartitionPlanCycle]:
        matched: list[AdaptivePartitionPlanCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_partition_plan_cycles(
    store: AdaptivePartitionPlanCycleStore,
    query: AdaptivePartitionPlanCycleQuery,
) -> list[AdaptivePartitionPlanCycle]:
    return query.apply(store.list())


class AdaptivePartitionPlanCycleStep(Protocol):
    """One step of the adaptive partition plan cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptivePartitionPlanCycle, value: float) -> float: ...


@dataclass
class TieredAdaptivePartitionPlanCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptivePartitionPlanCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptivePartitionPlanCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptivePartitionPlanCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAdaptivePartitionPlanCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptivePartitionPlanCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptivePartitionPlanCycleEngine:
    """Runs the adaptive partition plan cycle steps in order and keeps a trace of each."""

    steps: list[AdaptivePartitionPlanCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptivePartitionPlanCycle) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptivePartitionPlanCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_partition_plan_cycle_engine() -> AdaptivePartitionPlanCycleEngine:
    return AdaptivePartitionPlanCycleEngine(
        steps=[TieredAdaptivePartitionPlanCycleAdjuster(bounds=[1432.0, 5273.0, 8030.0], rates=[0.97, 0.94, 0.81]), CapAdaptivePartitionPlanCycleAdjuster(cap=48526.0), PercentAdaptivePartitionPlanCycleAdjuster(percent=-0.1)],
        trace=[],
        floor=0.3,
        ceiling=48569.0,
    )


@dataclass
class AdaptivePartitionPlanCycleView:
    """How screens and exports show a adaptive partition plan cycle."""

    code: str
    label_text: str
    weight_text: str
    capacity_text: str
    owner_id_text: str
    status_label: str


def to_adaptive_partition_plan_cycle_view(item: AdaptivePartitionPlanCycle) -> AdaptivePartitionPlanCycleView:
    return AdaptivePartitionPlanCycleView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 64),
        weight_text=format(item.weight, ".2f"),
        capacity_text=str(item.capacity),
        owner_id_text=truncate(item.owner_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_partition_plan_cycle_views(
    items: list[AdaptivePartitionPlanCycle],
) -> list[AdaptivePartitionPlanCycleView]:
    views: list[AdaptivePartitionPlanCycleView] = []
    for item in items:
        views.append(to_adaptive_partition_plan_cycle_view(item))
    return views


def sum_adaptive_partition_plan_cycle_view(view: AdaptivePartitionPlanCycleView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_weight + float(parsed_capacity)


def merge_adaptive_partition_plan_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_partition_plan_cycle(score: float) -> str:
    """Names the band a adaptive partition plan cycle score falls in."""
    if score < 26.5:
        return "minimal"
    if score < 29.7:
        return "critical"
    if score < 79.7:
        return "high"
    if score < 99.5:
        return "elevated"
    return "watch"


def summarize_seasonal_replay_manifests_for_cycle(items: list[SeasonalReplayManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_adaptive_partition_plan_cycles_from_manifest(
    items: list[SeasonalReplayManifest],
) -> list[AdaptivePartitionPlanCycle]:
    out: list[AdaptivePartitionPlanCycle] = []
    for item in items:
        derived = new_adaptive_partition_plan_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def score_adaptive_partition_plan_cycle(item: AdaptivePartitionPlanCycle) -> str:
    return seasonal_replay_manifest_bucket(item.projected_load())
