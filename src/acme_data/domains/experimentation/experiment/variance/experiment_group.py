"""Experiment groups: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ExperimentGroupStatus(StrEnum):
    """Where a experiment group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentGroup:
    """A experiment group. Its code is unique within a tenant."""

    code: str
    label: str
    source: str
    version: int
    title: str
    job_id: str
    priority: int
    duration_minutes: int
    freshness_hours: int
    updated_at: int
    status: ExperimentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentGroupStatus) -> bool:
        match self.status:
            case ExperimentGroupStatus.REQUESTED:
                match next_:
                    case ExperimentGroupStatus.GRANTED:
                        return True
                return False
            case ExperimentGroupStatus.GRANTED:
                match next_:
                    case ExperimentGroupStatus.EXPIRED:
                        return True
                return False
            case ExperimentGroupStatus.REVOKED:
                match next_:
                    case ExperimentGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) - float(self.version), 2)

    def copy(self) -> ExperimentGroup:
        return ExperimentGroup(
            code=self.code,
            label=self.label,
            source=self.source,
            version=self.version,
            title=self.title,
            job_id=self.job_id,
            priority=self.priority,
            duration_minutes=self.duration_minutes,
            freshness_hours=self.freshness_hours,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_experiment_group(code: str, label: str) -> ExperimentGroup:
    """Starts a experiment group in status requested."""
    return ExperimentGroup(
        code=code,
        label=label,
        source="",
        version=0,
        title="",
        job_id="",
        priority=0,
        duration_minutes=0,
        freshness_hours=0,
        updated_at=0,
        status=ExperimentGroupStatus.REQUESTED,
    )


class ExperimentGroupStore(Protocol):
    """Keeps experiment groups by code."""

    def find(self, code: str) -> ExperimentGroup | None: ...

    def save(self, item: ExperimentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentGroup]: ...


@dataclass
class MemoryExperimentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentGroup]
    order: list[str]

    def find(self, code: str) -> ExperimentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentGroup) -> None:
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

    def list(self) -> list[ExperimentGroup]:
        out: list[ExperimentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_group_store() -> ExperimentGroupStore:
    return MemoryExperimentGroupStore(items={}, order=[])


@dataclass
class CachedExperimentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentGroupStore
    entries: dict[str, ExperimentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentGroup]:
        return self.inner.list()


def new_cached_experiment_group_store(
    inner: MemoryExperimentGroupStore,
    ttl: int,
    clock: Clock,
) -> ExperimentGroupStore:
    return CachedExperimentGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentGroupQuery:
    """Selects experiment groups. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentGroup]) -> list[ExperimentGroup]:
        matched: list[ExperimentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_groups(store: ExperimentGroupStore, query: ExperimentGroupQuery) -> list[ExperimentGroup]:
    return query.apply(store.list())


class ExperimentGroupFactor(Protocol):
    """One step of the experiment group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentGroup, value: float) -> float: ...


@dataclass
class CapExperimentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentGroupVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ExperimentGroup, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedExperimentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExperimentGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExperimentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentGroupEngine:
    """Runs the experiment group steps in order and keeps a trace of each."""

    steps: list[ExperimentGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentGroup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_group_engine(flags: Registry) -> ExperimentGroupEngine:
    return ExperimentGroupEngine(
        steps=[CapExperimentGroupAdjuster(cap=49210.0), ExperimentGroupVersionOffsetAdjuster(weight=0.34), FlaggedExperimentGroupAdjuster(flags=flags, flag="experiment-group-default", percent=5.4), RoundingExperimentGroupAdjuster(step=0.25), PercentExperimentGroupAdjuster(percent=-13.6)],
        trace=[],
        floor=2.2,
        ceiling=94333.0,
    )


def experiment_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_experiment_group(score: float) -> str:
    """Names the band a experiment group score falls in."""
    if score < 10.7:
        return "watch"
    if score < 33.0:
        return "critical"
    if score < 95.6:
        return "minimal"
    if score < 97.0:
        return "elevated"
    return "medium"
