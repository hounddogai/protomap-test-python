"""Adaptive experiment preferences: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveExperimentPreferenceStatus(StrEnum):
    """Where a adaptive experiment preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveExperimentPreference:
    """A adaptive experiment preference. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    timezone: str
    tags: list[str]
    minimum: float
    archived: bool
    watermark: int
    status: AdaptiveExperimentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentPreferenceStatus) -> bool:
        match self.status:
            case AdaptiveExperimentPreferenceStatus.IDLE:
                match next_:
                    case AdaptiveExperimentPreferenceStatus.READY | AdaptiveExperimentPreferenceStatus.DRAINING:
                        return True
                return False
            case AdaptiveExperimentPreferenceStatus.WARMING:
                match next_:
                    case AdaptiveExperimentPreferenceStatus.READY | AdaptiveExperimentPreferenceStatus.STOPPED:
                        return True
                return False
            case AdaptiveExperimentPreferenceStatus.READY:
                return next_ == AdaptiveExperimentPreferenceStatus.DRAINING or next_ == AdaptiveExperimentPreferenceStatus.STOPPED
            case AdaptiveExperimentPreferenceStatus.DRAINING:
                return next_ == AdaptiveExperimentPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveExperimentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive experiment preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) - float(self.expires_at), 2)

    def copy(self) -> AdaptiveExperimentPreference:
        return AdaptiveExperimentPreference(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            timezone=self.timezone,
            tags=self.tags,
            minimum=self.minimum,
            archived=self.archived,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_experiment_preference(code: str, name: str) -> AdaptiveExperimentPreference:
    """Starts a adaptive experiment preference in status idle."""
    return AdaptiveExperimentPreference(
        code=code,
        name=name,
        expires_at=0,
        timezone="",
        tags=[],
        minimum=0.0,
        archived=False,
        watermark=0,
        status=AdaptiveExperimentPreferenceStatus.IDLE,
    )


class AdaptiveExperimentPreferenceStore(Protocol):
    """Keeps adaptive experiment preferences by code."""

    def find(self, code: str) -> AdaptiveExperimentPreference | None: ...

    def save(self, item: AdaptiveExperimentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExperimentPreference]: ...


@dataclass
class MemoryAdaptiveExperimentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExperimentPreference]
    order: list[str]

    def find(self, code: str) -> AdaptiveExperimentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExperimentPreference) -> None:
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

    def list(self) -> list[AdaptiveExperimentPreference]:
        out: list[AdaptiveExperimentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_experiment_preference_store() -> AdaptiveExperimentPreferenceStore:
    return MemoryAdaptiveExperimentPreferenceStore(items={}, order=[])


@dataclass
class CachedAdaptiveExperimentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExperimentPreferenceStore
    entries: dict[str, AdaptiveExperimentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExperimentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExperimentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExperimentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExperimentPreference]:
        return self.inner.list()


def new_cached_adaptive_experiment_preference_store(
    inner: MemoryAdaptiveExperimentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExperimentPreferenceStore:
    return CachedAdaptiveExperimentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExperimentPreferenceQuery:
    """Selects adaptive experiment preferences. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExperimentPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExperimentPreference]) -> list[AdaptiveExperimentPreference]:
        matched: list[AdaptiveExperimentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_experiment_preferences(
    store: AdaptiveExperimentPreferenceStore,
    query: AdaptiveExperimentPreferenceQuery,
) -> list[AdaptiveExperimentPreference]:
    return query.apply(store.list())


class AdaptiveExperimentPreferenceAdjuster(Protocol):
    """One step of the adaptive experiment preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExperimentPreference, value: float) -> float: ...


@dataclass
class NameAdaptiveExperimentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveExperimentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveExperimentPreferenceWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: AdaptiveExperimentPreference, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentAdaptiveExperimentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExperimentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExperimentPreferenceEngine:
    """Runs the adaptive experiment preference steps in order and keeps a trace of each."""

    steps: list[AdaptiveExperimentPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveExperimentPreference) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExperimentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_experiment_preference_engine() -> AdaptiveExperimentPreferenceEngine:
    return AdaptiveExperimentPreferenceEngine(
        steps=[NameAdaptiveExperimentPreferenceAdjuster(factors={"north": 1.04, "central": 1.24}), AdaptiveExperimentPreferenceWatermarkOffsetAdjuster(weight=1.75), PercentAdaptiveExperimentPreferenceAdjuster(percent=-10.0)],
        trace=[],
        floor=4.1,
        ceiling=93525.0,
    )


def probe_adaptive_experiment_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-experiment-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_experiment_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_experiment_preference(score: float) -> str:
    """Names the band a adaptive experiment preference score falls in."""
    if score < 38.5:
        return "elevated"
    if score < 78.4:
        return "high"
    if score < 86.1:
        return "ok"
    return "low"
