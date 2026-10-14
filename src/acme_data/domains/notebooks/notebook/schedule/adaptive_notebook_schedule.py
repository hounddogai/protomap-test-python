"""Adaptive notebook schedules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveNotebookScheduleStatus(StrEnum):
    """Where a adaptive notebook schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveNotebookSchedule:
    """A adaptive notebook schedule. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    threshold: float
    discount: float
    status: AdaptiveNotebookScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookScheduleStatus) -> bool:
        match self.status:
            case AdaptiveNotebookScheduleStatus.DRAFT:
                match next_:
                    case AdaptiveNotebookScheduleStatus.ACTIVE | AdaptiveNotebookScheduleStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveNotebookScheduleStatus.PENDING:
                match next_:
                    case AdaptiveNotebookScheduleStatus.ACTIVE:
                        return True
                return False
            case AdaptiveNotebookScheduleStatus.ACTIVE:
                return next_ == AdaptiveNotebookScheduleStatus.SUSPENDED or next_ == AdaptiveNotebookScheduleStatus.CLOSED
            case AdaptiveNotebookScheduleStatus.SUSPENDED:
                match next_:
                    case AdaptiveNotebookScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveNotebookScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.discount + self.threshold, 2)

    def copy(self) -> AdaptiveNotebookSchedule:
        return AdaptiveNotebookSchedule(
            code=self.code,
            label=self.label,
            notes=self.notes,
            threshold=self.threshold,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_notebook_schedule(code: str, label: str) -> AdaptiveNotebookSchedule:
    """Starts a adaptive notebook schedule in status draft."""
    return AdaptiveNotebookSchedule(
        code=code,
        label=label,
        notes="",
        threshold=0.0,
        discount=0.0,
        status=AdaptiveNotebookScheduleStatus.DRAFT,
    )


class AdaptiveNotebookScheduleStore(Protocol):
    """Keeps adaptive notebook schedules by code."""

    def find(self, code: str) -> AdaptiveNotebookSchedule | None: ...

    def save(self, item: AdaptiveNotebookSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveNotebookSchedule]: ...


@dataclass
class MemoryAdaptiveNotebookScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveNotebookSchedule]
    order: list[str]

    def find(self, code: str) -> AdaptiveNotebookSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveNotebookSchedule) -> None:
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

    def list(self) -> list[AdaptiveNotebookSchedule]:
        out: list[AdaptiveNotebookSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_notebook_schedule_store() -> AdaptiveNotebookScheduleStore:
    return MemoryAdaptiveNotebookScheduleStore(items={}, order=[])


@dataclass
class CachedAdaptiveNotebookScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveNotebookScheduleStore
    entries: dict[str, AdaptiveNotebookSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveNotebookSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveNotebookSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveNotebookSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveNotebookSchedule]:
        return self.inner.list()


def new_cached_adaptive_notebook_schedule_store(
    inner: MemoryAdaptiveNotebookScheduleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveNotebookScheduleStore:
    return CachedAdaptiveNotebookScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveNotebookScheduleQuery:
    """Selects adaptive notebook schedules. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveNotebookSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveNotebookSchedule]) -> list[AdaptiveNotebookSchedule]:
        matched: list[AdaptiveNotebookSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_notebook_schedules(
    store: AdaptiveNotebookScheduleStore,
    query: AdaptiveNotebookScheduleQuery,
) -> list[AdaptiveNotebookSchedule]:
    return query.apply(store.list())


class AdaptiveNotebookScheduleFactor(Protocol):
    """One step of the adaptive notebook schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float: ...


@dataclass
class LabelAdaptiveNotebookScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveNotebookScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveNotebookScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveNotebookScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveNotebookScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveNotebookScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveNotebookSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveNotebookScheduleEngine:
    """Runs the adaptive notebook schedule steps in order and keeps a trace of each."""

    steps: list[AdaptiveNotebookScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveNotebookSchedule) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[AdaptiveNotebookSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_notebook_schedule_engine(flags: Registry) -> AdaptiveNotebookScheduleEngine:
    return AdaptiveNotebookScheduleEngine(
        steps=[LabelAdaptiveNotebookScheduleAdjuster(factors={"south": 1.3}), PercentAdaptiveNotebookScheduleAdjuster(percent=-13.6), TieredAdaptiveNotebookScheduleAdjuster(bounds=[50.0, 6162.0, 6568.0], rates=[1.11, 1.13, 1.11]), CapAdaptiveNotebookScheduleAdjuster(cap=10449.0), FlaggedAdaptiveNotebookScheduleAdjuster(flags=flags, flag="adaptive-notebook-schedule-global", percent=3.5), RoundingAdaptiveNotebookScheduleAdjuster(step=0.25)],
        trace=[],
        floor=3.9,
        ceiling=59858.8,
    )


def probe_adaptive_notebook_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-notebook-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_notebook_schedule(score: float) -> str:
    """Names the band a adaptive notebook schedule score falls in."""
    if score < 24.0:
        return "critical"
    if score < 54.2:
        return "low"
    if score < 71.1:
        return "high"
    if score < 72.1:
        return "ok"
    return "watch"


def merge_adaptive_notebook_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
