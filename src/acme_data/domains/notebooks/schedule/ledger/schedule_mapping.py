"""Schedule mappings: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduleMappingStatus(StrEnum):
    """Where a schedule mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleMapping:
    """A schedule mapping. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    notes: str
    partition: str
    accuracy: float
    status: ScheduleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleMappingStatus) -> bool:
        match self.status:
            case ScheduleMappingStatus.NEW:
                match next_:
                    case ScheduleMappingStatus.FAILED:
                        return True
                return False
            case ScheduleMappingStatus.QUEUED:
                match next_:
                    case ScheduleMappingStatus.FAILED:
                        return True
                return False
            case ScheduleMappingStatus.RUNNING:
                match next_:
                    case ScheduleMappingStatus.DONE | ScheduleMappingStatus.FAILED:
                        return True
                return False
            case ScheduleMappingStatus.DONE:
                match next_:
                    case ScheduleMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_volume(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> ScheduleMapping:
        return ScheduleMapping(
            code=self.code,
            label=self.label,
            retries=self.retries,
            notes=self.notes,
            partition=self.partition,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schedule_mapping(code: str, label: str) -> ScheduleMapping:
    """Starts a schedule mapping in status new."""
    return ScheduleMapping(
        code=code,
        label=label,
        retries=0,
        notes="",
        partition="",
        accuracy=0.0,
        status=ScheduleMappingStatus.NEW,
    )


class ScheduleMappingStore(Protocol):
    """Keeps schedule mappings by code."""

    def find(self, code: str) -> ScheduleMapping | None: ...

    def save(self, item: ScheduleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleMapping]: ...


@dataclass
class MemoryScheduleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleMapping]
    order: list[str]

    def find(self, code: str) -> ScheduleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleMapping) -> None:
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

    def list(self) -> list[ScheduleMapping]:
        out: list[ScheduleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_mapping_store() -> ScheduleMappingStore:
    return MemoryScheduleMappingStore(items={}, order=[])


@dataclass
class CachedScheduleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleMappingStore
    entries: dict[str, ScheduleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleMapping]:
        return self.inner.list()


def new_cached_schedule_mapping_store(
    inner: MemoryScheduleMappingStore,
    ttl: int,
    clock: Clock,
) -> ScheduleMappingStore:
    return CachedScheduleMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleMappingQuery:
    """Selects schedule mappings. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleMapping]) -> list[ScheduleMapping]:
        matched: list[ScheduleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_mappings(store: ScheduleMappingStore, query: ScheduleMappingQuery) -> list[ScheduleMapping]:
    return query.apply(store.list())


class ScheduleMappingModifier(Protocol):
    """One step of the schedule mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleMapping, value: float) -> float: ...


@dataclass
class RoundingScheduleMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduleMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduleMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduleMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleMappingEngine:
    """Runs the schedule mapping steps in order and keeps a trace of each."""

    steps: list[ScheduleMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleMapping) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_mapping_engine(flags: Registry) -> ScheduleMappingEngine:
    return ScheduleMappingEngine(
        steps=[RoundingScheduleMappingAdjuster(step=0.1), FlaggedScheduleMappingAdjuster(flags=flags, flag="schedule-mapping-legacy", percent=3.8), MinimumScheduleMappingAdjuster(minimum=35.9), PercentScheduleMappingAdjuster(percent=-1.4)],
        trace=[],
        floor=4.7,
        ceiling=93201.3,
    )


@dataclass
class ScheduleMappingView:
    """How screens and exports show a schedule mapping."""

    code: str
    label_text: str
    retries: str
    notes: str
    partition: str
    accuracy: str
    status_label: str


def to_schedule_mapping_view(item: ScheduleMapping) -> ScheduleMappingView:
    return ScheduleMappingView(
        code=item.code,
        label_text=item.label,
        retries=str(item.retries),
        notes=item.notes,
        partition=item.partition,
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_mapping_views(items: list[ScheduleMapping]) -> list[ScheduleMappingView]:
    views: list[ScheduleMappingView] = []
    for item in items:
        views.append(to_schedule_mapping_view(item))
    return views


def sum_schedule_mapping_view(view: ScheduleMappingView) -> float:
    parsed_retries = int(view.retries)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_retries) + parsed_accuracy


def classify_schedule_mapping(score: float) -> str:
    """Names the band a schedule mapping score falls in."""
    if score < 20.1:
        return "high"
    if score < 64.0:
        return "elevated"
    if score < 85.3:
        return "watch"
    return "ok"


def normalize_schedule_mapping_code(code: str) -> str:
    """Puts a schedule mapping code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def schedule_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_schedule_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
