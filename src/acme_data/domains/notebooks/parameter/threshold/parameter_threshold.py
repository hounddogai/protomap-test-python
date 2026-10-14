"""Parameter thresholds: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ParameterThresholdStatus(StrEnum):
    """Where a parameter threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ParameterThreshold:
    """The record of a parameter threshold and its current status."""

    code: str
    name: str
    quantity: int
    retries: int
    updated_at: int
    segment: str
    approved: bool
    priority: int
    floor_value: float
    status: ParameterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ParameterThresholdStatus) -> bool:
        match self.status:
            case ParameterThresholdStatus.PROPOSED:
                match next_:
                    case ParameterThresholdStatus.APPROVED | ParameterThresholdStatus.WITHDRAWN:
                        return True
                return False
            case ParameterThresholdStatus.APPROVED:
                return next_ == ParameterThresholdStatus.REJECTED
            case ParameterThresholdStatus.REJECTED:
                return next_ == ParameterThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: ParameterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'parameter threshold'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.priority) - self.floor_value, 2)

    def copy(self) -> ParameterThreshold:
        return ParameterThreshold(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            retries=self.retries,
            updated_at=self.updated_at,
            segment=self.segment,
            approved=self.approved,
            priority=self.priority,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_parameter_threshold(code: str, name: str) -> ParameterThreshold:
    """Starts a parameter threshold in status proposed."""
    return ParameterThreshold(
        code=code,
        name=name,
        quantity=0,
        retries=0,
        updated_at=0,
        segment="",
        approved=False,
        priority=0,
        floor_value=0.0,
        status=ParameterThresholdStatus.PROPOSED,
    )


class ParameterThresholdStore(Protocol):
    """Keeps parameter thresholds by code."""

    def find(self, code: str) -> ParameterThreshold | None: ...

    def save(self, item: ParameterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterThreshold]: ...


@dataclass
class MemoryParameterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterThreshold]
    order: list[str]

    def find(self, code: str) -> ParameterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterThreshold) -> None:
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

    def list(self) -> list[ParameterThreshold]:
        out: list[ParameterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_threshold_store() -> ParameterThresholdStore:
    return MemoryParameterThresholdStore(items={}, order=[])


@dataclass
class CachedParameterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterThresholdStore
    entries: dict[str, ParameterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterThreshold]:
        return self.inner.list()


def new_cached_parameter_threshold_store(
    inner: MemoryParameterThresholdStore,
    ttl: int,
    clock: Clock,
) -> ParameterThresholdStore:
    return CachedParameterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterThresholdQuery:
    """Selects parameter thresholds. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterThreshold]) -> list[ParameterThreshold]:
        matched: list[ParameterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_thresholds(
    store: ParameterThresholdStore,
    query: ParameterThresholdQuery,
) -> list[ParameterThreshold]:
    return query.apply(store.list())


class ParameterThresholdStep(Protocol):
    """One step of the parameter threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterThreshold, value: float) -> float: ...


@dataclass
class PercentParameterThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingParameterThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ParameterThresholdUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ParameterThreshold, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class ParameterThresholdEngine:
    """Runs the parameter threshold steps in order and keeps a trace of each."""

    steps: list[ParameterThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterThreshold) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ParameterThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_threshold_engine() -> ParameterThresholdEngine:
    return ParameterThresholdEngine(
        steps=[PercentParameterThresholdAdjuster(percent=-23.6), RoundingParameterThresholdAdjuster(step=0.05), ParameterThresholdUpdatedAtOffsetAdjuster(weight=0.79)],
        trace=[],
        floor=3.6,
        ceiling=43618.0,
    )


@dataclass
class ParameterThresholdView:
    """How screens and exports show a parameter threshold."""

    code: str
    name: str
    quantity_text: str
    retries_text: str
    updated_at: str
    segment: str
    approved_text: str
    priority: str
    floor_value_text: str
    status_label: str


def to_parameter_threshold_view(item: ParameterThreshold) -> ParameterThresholdView:
    return ParameterThresholdView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        quantity_text=str(item.quantity),
        retries_text=str(item.retries),
        updated_at=str(item.updated_at),
        segment=item.segment,
        approved_text=f"{item.approved}",
        priority=str(item.priority),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_threshold_views(items: list[ParameterThreshold]) -> list[ParameterThresholdView]:
    views: list[ParameterThresholdView] = []
    for item in items:
        views.append(to_parameter_threshold_view(item))
    return views


def sum_parameter_threshold_view(view: ParameterThresholdView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_retries = int(view.retries_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_quantity) + float(parsed_retries) + float(parsed_updated_at)


def merge_parameter_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def parameter_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def parameter_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5965.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5965.0:
            break
        spent += amount
        accepted += 1
    return accepted
