"""Incident overrides: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IncidentOverrideStatus(StrEnum):
    """Where a incident override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IncidentOverride:
    """One incident override, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    ratio: float
    watermark: int
    status: IncidentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IncidentOverrideStatus) -> bool:
        match self.status:
            case IncidentOverrideStatus.OPEN:
                return next_ == IncidentOverrideStatus.REOPENED or next_ == IncidentOverrideStatus.ARCHIVED
            case IncidentOverrideStatus.IN_REVIEW:
                match next_:
                    case IncidentOverrideStatus.REOPENED:
                        return True
                return False
            case IncidentOverrideStatus.RESOLVED:
                return next_ == IncidentOverrideStatus.REOPENED or next_ == IncidentOverrideStatus.ARCHIVED
            case IncidentOverrideStatus.REOPENED:
                match next_:
                    case IncidentOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(self.ratio - float(self.watermark), 2)

    def copy(self) -> IncidentOverride:
        return IncidentOverride(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            ratio=self.ratio,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_incident_override(code: str, label: str) -> IncidentOverride:
    """Starts a incident override in status open."""
    return IncidentOverride(
        code=code,
        label=label,
        external_ref="",
        ratio=0.0,
        watermark=0,
        status=IncidentOverrideStatus.OPEN,
    )


class IncidentOverrideStore(Protocol):
    """Keeps incident overrides by code."""

    def find(self, code: str) -> IncidentOverride | None: ...

    def save(self, item: IncidentOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentOverride]: ...


@dataclass
class MemoryIncidentOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentOverride]
    order: list[str]

    def find(self, code: str) -> IncidentOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentOverride) -> None:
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

    def list(self) -> list[IncidentOverride]:
        out: list[IncidentOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_override_store() -> IncidentOverrideStore:
    return MemoryIncidentOverrideStore(items={}, order=[])


@dataclass
class CachedIncidentOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentOverrideStore
    entries: dict[str, IncidentOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentOverride]:
        return self.inner.list()


def new_cached_incident_override_store(
    inner: MemoryIncidentOverrideStore,
    ttl: int,
    clock: Clock,
) -> IncidentOverrideStore:
    return CachedIncidentOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentOverrideQuery:
    """Selects incident overrides. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentOverride]) -> list[IncidentOverride]:
        matched: list[IncidentOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_overrides(store: IncidentOverrideStore, query: IncidentOverrideQuery) -> list[IncidentOverride]:
    return query.apply(store.list())


class IncidentOverrideAdjuster(Protocol):
    """One step of the incident override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentOverride, value: float) -> float: ...


@dataclass
class TieredIncidentOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentIncidentOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIncidentOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIncidentOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class IncidentOverrideEngine:
    """Runs the incident override steps in order and keeps a trace of each."""

    steps: list[IncidentOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentOverride) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[IncidentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_override_engine(flags: Registry) -> IncidentOverrideEngine:
    return IncidentOverrideEngine(
        steps=[TieredIncidentOverrideAdjuster(bounds=[5074.0, 7615.0], rates=[0.8, 1.05]), PercentIncidentOverrideAdjuster(percent=14.9), FlaggedIncidentOverrideAdjuster(flags=flags, flag="incident-override-scheduled", percent=5.8), CapIncidentOverrideAdjuster(cap=20191.0)],
        trace=[],
        floor=0.5,
        ceiling=23725.6,
    )


def incident_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54813.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54813.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_incident_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
