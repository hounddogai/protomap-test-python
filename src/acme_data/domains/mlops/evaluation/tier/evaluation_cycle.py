"""Evaluation cycles: the record, its stores, calculation, views, and policies."""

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


class EvaluationCycleStatus(StrEnum):
    """Where a evaluation cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class EvaluationCycle:
    """A evaluation cycle as the evaluation team keeps it."""

    code: str
    label: str
    phone: str
    accuracy: float
    created_at: int
    starts_at: int
    owner_id: str
    schema_version: int
    title: str
    status: EvaluationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: EvaluationCycleStatus) -> bool:
        match self.status:
            case EvaluationCycleStatus.PROPOSED:
                match next_:
                    case EvaluationCycleStatus.APPROVED:
                        return True
                return False
            case EvaluationCycleStatus.APPROVED:
                match next_:
                    case EvaluationCycleStatus.REJECTED:
                        return True
                return False
            case EvaluationCycleStatus.REJECTED:
                return next_ == EvaluationCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: EvaluationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(self.accuracy + float(self.schema_version), 2)

    def copy(self) -> EvaluationCycle:
        return EvaluationCycle(
            code=self.code,
            label=self.label,
            phone=self.phone,
            accuracy=self.accuracy,
            created_at=self.created_at,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_cycle(code: str, label: str) -> EvaluationCycle:
    """Starts a evaluation cycle in status proposed."""
    return EvaluationCycle(
        code=code,
        label=label,
        phone="",
        accuracy=0.0,
        created_at=0,
        starts_at=0,
        owner_id="",
        schema_version=0,
        title="",
        status=EvaluationCycleStatus.PROPOSED,
    )


class EvaluationCycleStore(Protocol):
    """Keeps evaluation cycles by code."""

    def find(self, code: str) -> EvaluationCycle | None: ...

    def save(self, item: EvaluationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationCycle]: ...


@dataclass
class MemoryEvaluationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationCycle]
    order: list[str]

    def find(self, code: str) -> EvaluationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationCycle) -> None:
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

    def list(self) -> list[EvaluationCycle]:
        out: list[EvaluationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_cycle_store() -> EvaluationCycleStore:
    return MemoryEvaluationCycleStore(items={}, order=[])


@dataclass
class CachedEvaluationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationCycleStore
    entries: dict[str, EvaluationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationCycle]:
        return self.inner.list()


def new_cached_evaluation_cycle_store(
    inner: MemoryEvaluationCycleStore,
    ttl: int,
    clock: Clock,
) -> EvaluationCycleStore:
    return CachedEvaluationCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationCycleQuery:
    """Selects evaluation cycles. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationCycle]) -> list[EvaluationCycle]:
        matched: list[EvaluationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_cycles(store: EvaluationCycleStore, query: EvaluationCycleQuery) -> list[EvaluationCycle]:
    return query.apply(store.list())


class EvaluationCycleModifier(Protocol):
    """One step of the evaluation cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationCycle, value: float) -> float: ...


@dataclass
class TieredEvaluationCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingEvaluationCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedEvaluationCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentEvaluationCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationCycleAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: EvaluationCycle, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class EvaluationCycleEngine:
    """Runs the evaluation cycle steps in order and keeps a trace of each."""

    steps: list[EvaluationCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationCycle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_cycle_engine(flags: Registry) -> EvaluationCycleEngine:
    return EvaluationCycleEngine(
        steps=[TieredEvaluationCycleAdjuster(bounds=[7330.0, 7750.0, 9544.0], rates=[0.95, 1.04, 1.09]), RoundingEvaluationCycleAdjuster(step=5.0), FlaggedEvaluationCycleAdjuster(flags=flags, flag="evaluation-cycle-adaptive", percent=4.0), PercentEvaluationCycleAdjuster(percent=-13.4), EvaluationCycleAccuracyOffsetAdjuster(weight=1.44)],
        trace=[],
        floor=2.7,
        ceiling=98611.9,
    )


@dataclass
class EvaluationCycleView:
    """How screens and exports show a evaluation cycle."""

    code_text: str
    label_text: str
    phone: str
    accuracy: str
    created_at_text: str
    starts_at: str
    owner_id: str
    schema_version_text: str
    title_text: str
    status_label: str


def to_evaluation_cycle_view(item: EvaluationCycle) -> EvaluationCycleView:
    return EvaluationCycleView(
        code_text=item.code,
        label_text=item.label,
        phone=truncate(item.phone, 120),
        accuracy=format(item.accuracy, ".2f"),
        created_at_text=str(item.created_at),
        starts_at=str(item.starts_at),
        owner_id=item.owner_id,
        schema_version_text=str(item.schema_version),
        title_text=truncate(item.title, 80),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_cycle_views(items: list[EvaluationCycle]) -> list[EvaluationCycleView]:
    views: list[EvaluationCycleView] = []
    for item in items:
        views.append(to_evaluation_cycle_view(item))
    return views


def sum_evaluation_cycle_view(view: EvaluationCycleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_created_at = int(view.created_at_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_accuracy + float(parsed_created_at) + float(parsed_starts_at)


def probe_evaluation_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("evaluation-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def evaluation_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_evaluation_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
