"""Schema batches: the record, its stores, calculation, views, and policies."""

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


class SchemaBatchStatus(StrEnum):
    """Where a schema batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaBatch:
    """The record of a schema batch and its current status."""

    code: str
    label: str
    updated_at: int
    feature_name: str
    channel: str
    column: str
    job_id: str
    limit: int
    timezone: str
    starts_at: int
    title: str
    status: SchemaBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaBatchStatus) -> bool:
        match self.status:
            case SchemaBatchStatus.IDLE:
                return next_ == SchemaBatchStatus.WARMING or next_ == SchemaBatchStatus.STOPPED
            case SchemaBatchStatus.WARMING:
                match next_:
                    case SchemaBatchStatus.STOPPED:
                        return True
                return False
            case SchemaBatchStatus.READY:
                match next_:
                    case SchemaBatchStatus.DRAINING | SchemaBatchStatus.STOPPED:
                        return True
                return False
            case SchemaBatchStatus.DRAINING:
                match next_:
                    case SchemaBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.starts_at) + float(self.limit), 2)

    def copy(self) -> SchemaBatch:
        return SchemaBatch(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            feature_name=self.feature_name,
            channel=self.channel,
            column=self.column,
            job_id=self.job_id,
            limit=self.limit,
            timezone=self.timezone,
            starts_at=self.starts_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schema_batch(code: str, label: str) -> SchemaBatch:
    """Starts a schema batch in status idle."""
    return SchemaBatch(
        code=code,
        label=label,
        updated_at=0,
        feature_name="",
        channel="",
        column="",
        job_id="",
        limit=0,
        timezone="",
        starts_at=0,
        title="",
        status=SchemaBatchStatus.IDLE,
    )


class SchemaBatchStore(Protocol):
    """Keeps schema batches by code."""

    def find(self, code: str) -> SchemaBatch | None: ...

    def save(self, item: SchemaBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaBatch]: ...


@dataclass
class MemorySchemaBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaBatch]
    order: list[str]

    def find(self, code: str) -> SchemaBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaBatch) -> None:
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

    def list(self) -> list[SchemaBatch]:
        out: list[SchemaBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_batch_store() -> SchemaBatchStore:
    return MemorySchemaBatchStore(items={}, order=[])


@dataclass
class CachedSchemaBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaBatchStore
    entries: dict[str, SchemaBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaBatch]:
        return self.inner.list()


def new_cached_schema_batch_store(inner: MemorySchemaBatchStore, ttl: int, clock: Clock) -> SchemaBatchStore:
    return CachedSchemaBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaBatchQuery:
    """Selects schema batches. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaBatch]) -> list[SchemaBatch]:
        matched: list[SchemaBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_batches(store: SchemaBatchStore, query: SchemaBatchQuery) -> list[SchemaBatch]:
    return query.apply(store.list())


class SchemaBatchStep(Protocol):
    """One step of the schema batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaBatch, value: float) -> float: ...


@dataclass
class FlaggedSchemaBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSchemaBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaBatchUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapSchemaBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelSchemaBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSchemaBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaBatchEngine:
    """Runs the schema batch steps in order and keeps a trace of each."""

    steps: list[SchemaBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SchemaBatch) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schema_batch_engine(flags: Registry) -> SchemaBatchEngine:
    return SchemaBatchEngine(
        steps=[FlaggedSchemaBatchAdjuster(flags=flags, flag="schema-batch-regional", percent=-2.2), RoundingSchemaBatchAdjuster(step=0.05), SchemaBatchUpdatedAtOffsetAdjuster(weight=0.1), CapSchemaBatchAdjuster(cap=19844.0), ChannelSchemaBatchAdjuster(factors={"north": 1.19, "online": 1.18, "south": 1.09}), MinimumSchemaBatchAdjuster(minimum=17.2)],
        trace=[],
        floor=1.7,
        ceiling=97520.7,
    )


@dataclass
class SchemaBatchView:
    """How screens and exports show a schema batch."""

    code: str
    label_text: str
    updated_at_text: str
    feature_name_text: str
    channel_text: str
    column: str
    job_id: str
    limit: str
    timezone_text: str
    starts_at_text: str
    title: str
    status_label: str


def to_schema_batch_view(item: SchemaBatch) -> SchemaBatchView:
    return SchemaBatchView(
        code=truncate(item.code, 120),
        label_text=truncate(item.label, 40),
        updated_at_text=str(item.updated_at),
        feature_name_text=item.feature_name,
        channel_text=truncate(item.channel, 64),
        column=item.column,
        job_id=truncate(item.job_id, 64),
        limit=str(item.limit),
        timezone_text=item.timezone,
        starts_at_text=str(item.starts_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_schema_batch_views(items: list[SchemaBatch]) -> list[SchemaBatchView]:
    views: list[SchemaBatchView] = []
    for item in items:
        views.append(to_schema_batch_view(item))
    return views


def sum_schema_batch_view(view: SchemaBatchView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_limit = int(view.limit)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_updated_at) + float(parsed_limit) + float(parsed_starts_at)


def schema_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_schema_batch(score: float) -> str:
    """Names the band a schema batch score falls in."""
    if score < 24.5:
        return "high"
    if score < 53.6:
        return "elevated"
    if score < 58.4:
        return "critical"
    if score < 60.1:
        return "low"
    return "ok"


def merge_schema_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_schema_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
