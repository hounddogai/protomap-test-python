"""Pending experiment overrides: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingExperimentOverrideStatus(StrEnum):
    """Where a pending experiment override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingExperimentOverride:
    """A pending experiment override. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    summary: str
    maximum: float
    capacity: int
    locale: str
    status: PendingExperimentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExperimentOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingExperimentOverrideStatus) -> bool:
        match self.status:
            case PendingExperimentOverrideStatus.CREATED:
                return next_ == PendingExperimentOverrideStatus.PUBLISHED or next_ == PendingExperimentOverrideStatus.RETIRED
            case PendingExperimentOverrideStatus.VALIDATED:
                return next_ == PendingExperimentOverrideStatus.RETIRED
            case PendingExperimentOverrideStatus.PUBLISHED:
                match next_:
                    case PendingExperimentOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExperimentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending experiment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.capacity) * self.maximum, 2)

    def copy(self) -> PendingExperimentOverride:
        return PendingExperimentOverride(
            code=self.code,
            label=self.label,
            currency=self.currency,
            summary=self.summary,
            maximum=self.maximum,
            capacity=self.capacity,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_experiment_override(code: str, label: str) -> PendingExperimentOverride:
    """Starts a pending experiment override in status created."""
    return PendingExperimentOverride(
        code=code,
        label=label,
        currency="",
        summary="",
        maximum=0.0,
        capacity=0,
        locale="",
        status=PendingExperimentOverrideStatus.CREATED,
    )


class PendingExperimentOverrideStore(Protocol):
    """Keeps pending experiment overrides by code."""

    def find(self, code: str) -> PendingExperimentOverride | None: ...

    def save(self, item: PendingExperimentOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExperimentOverride]: ...


@dataclass
class MemoryPendingExperimentOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExperimentOverride]
    order: list[str]

    def find(self, code: str) -> PendingExperimentOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExperimentOverride) -> None:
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

    def list(self) -> list[PendingExperimentOverride]:
        out: list[PendingExperimentOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_experiment_override_store() -> PendingExperimentOverrideStore:
    return MemoryPendingExperimentOverrideStore(items={}, order=[])


@dataclass
class CachedPendingExperimentOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExperimentOverrideStore
    entries: dict[str, PendingExperimentOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExperimentOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExperimentOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExperimentOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExperimentOverride]:
        return self.inner.list()


def new_cached_pending_experiment_override_store(
    inner: MemoryPendingExperimentOverrideStore,
    ttl: int,
    clock: Clock,
) -> PendingExperimentOverrideStore:
    return CachedPendingExperimentOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExperimentOverrideQuery:
    """Selects pending experiment overrides. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExperimentOverride) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExperimentOverride]) -> list[PendingExperimentOverride]:
        matched: list[PendingExperimentOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_experiment_overrides(
    store: PendingExperimentOverrideStore,
    query: PendingExperimentOverrideQuery,
) -> list[PendingExperimentOverride]:
    return query.apply(store.list())


class PendingExperimentOverrideStep(Protocol):
    """One step of the pending experiment override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingExperimentOverride, value: float) -> float: ...


@dataclass
class MinimumPendingExperimentOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingExperimentOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingExperimentOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingExperimentOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingExperimentOverrideMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PendingExperimentOverride, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PendingExperimentOverrideEngine:
    """Runs the pending experiment override steps in order and keeps a trace of each."""

    steps: list[PendingExperimentOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingExperimentOverride) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingExperimentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_experiment_override_engine() -> PendingExperimentOverrideEngine:
    return PendingExperimentOverrideEngine(
        steps=[MinimumPendingExperimentOverrideAdjuster(minimum=3.4), PercentPendingExperimentOverrideAdjuster(percent=-23.9), PendingExperimentOverrideMaximumOffsetAdjuster(weight=1.16)],
        trace=[],
        floor=0.4,
        ceiling=65793.4,
    )


@dataclass
class PendingExperimentOverrideView:
    """How screens and exports show a pending experiment override."""

    code: str
    label: str
    currency: str
    summary: str
    maximum_text: str
    capacity: str
    locale: str
    status_label: str


def to_pending_experiment_override_view(item: PendingExperimentOverride) -> PendingExperimentOverrideView:
    return PendingExperimentOverrideView(
        code=item.code,
        label=item.label,
        currency=item.currency,
        summary=item.summary,
        maximum_text=format(item.maximum, ".2f"),
        capacity=str(item.capacity),
        locale=truncate(item.locale, 80),
        status_label=f"{item.status}".upper(),
    )


def to_pending_experiment_override_views(
    items: list[PendingExperimentOverride],
) -> list[PendingExperimentOverrideView]:
    views: list[PendingExperimentOverrideView] = []
    for item in items:
        views.append(to_pending_experiment_override_view(item))
    return views


def sum_pending_experiment_override_view(view: PendingExperimentOverrideView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_capacity = int(view.capacity)
    return parsed_maximum + float(parsed_capacity)


def pending_experiment_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_experiment_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
