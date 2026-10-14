"""Weighted guardrail batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedGuardrailBatchStatus(StrEnum):
    """Where a weighted guardrail batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedGuardrailBatch:
    """A weighted guardrail batch as the guardrail team keeps it."""

    code: str
    title: str
    drift: float
    accuracy: float
    partition: str
    created_at: int
    checksum: str
    maximum: float
    version: int
    column: str
    sequence: int
    status: WeightedGuardrailBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGuardrailBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedGuardrailBatchStatus) -> bool:
        match self.status:
            case WeightedGuardrailBatchStatus.IDLE:
                match next_:
                    case WeightedGuardrailBatchStatus.READY:
                        return True
                return False
            case WeightedGuardrailBatchStatus.WARMING:
                return next_ == WeightedGuardrailBatchStatus.READY
            case WeightedGuardrailBatchStatus.READY:
                return next_ == WeightedGuardrailBatchStatus.DRAINING
            case WeightedGuardrailBatchStatus.DRAINING:
                return next_ == WeightedGuardrailBatchStatus.STOPPED
        return False

    def move_to(self, next_: WeightedGuardrailBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted guardrail batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.drift - self.accuracy, 2)

    def copy(self) -> WeightedGuardrailBatch:
        return WeightedGuardrailBatch(
            code=self.code,
            title=self.title,
            drift=self.drift,
            accuracy=self.accuracy,
            partition=self.partition,
            created_at=self.created_at,
            checksum=self.checksum,
            maximum=self.maximum,
            version=self.version,
            column=self.column,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_guardrail_batch(code: str, title: str) -> WeightedGuardrailBatch:
    """Starts a weighted guardrail batch in status idle."""
    return WeightedGuardrailBatch(
        code=code,
        title=title,
        drift=0.0,
        accuracy=0.0,
        partition="",
        created_at=0,
        checksum="",
        maximum=0.0,
        version=0,
        column="",
        sequence=0,
        status=WeightedGuardrailBatchStatus.IDLE,
    )


class WeightedGuardrailBatchStore(Protocol):
    """Keeps weighted guardrail batches by code."""

    def find(self, code: str) -> WeightedGuardrailBatch | None: ...

    def save(self, item: WeightedGuardrailBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGuardrailBatch]: ...


@dataclass
class MemoryWeightedGuardrailBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGuardrailBatch]
    order: list[str]

    def find(self, code: str) -> WeightedGuardrailBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGuardrailBatch) -> None:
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

    def list(self) -> list[WeightedGuardrailBatch]:
        out: list[WeightedGuardrailBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_guardrail_batch_store() -> WeightedGuardrailBatchStore:
    return MemoryWeightedGuardrailBatchStore(items={}, order=[])


@dataclass
class CachedWeightedGuardrailBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGuardrailBatchStore
    entries: dict[str, WeightedGuardrailBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGuardrailBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGuardrailBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGuardrailBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGuardrailBatch]:
        return self.inner.list()


def new_cached_weighted_guardrail_batch_store(
    inner: MemoryWeightedGuardrailBatchStore,
    ttl: int,
    clock: Clock,
) -> WeightedGuardrailBatchStore:
    return CachedWeightedGuardrailBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGuardrailBatchQuery:
    """Selects weighted guardrail batches. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGuardrailBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGuardrailBatch]) -> list[WeightedGuardrailBatch]:
        matched: list[WeightedGuardrailBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_guardrail_batches(
    store: WeightedGuardrailBatchStore,
    query: WeightedGuardrailBatchQuery,
) -> list[WeightedGuardrailBatch]:
    return query.apply(store.list())


class WeightedGuardrailBatchFactor(Protocol):
    """One step of the weighted guardrail batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float: ...


@dataclass
class PercentWeightedGuardrailBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedGuardrailBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedGuardrailBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedWeightedGuardrailBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedGuardrailBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedGuardrailBatchAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: WeightedGuardrailBatch, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class WeightedGuardrailBatchEngine:
    """Runs the weighted guardrail batch steps in order and keeps a trace of each."""

    steps: list[WeightedGuardrailBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedGuardrailBatch) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedGuardrailBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_guardrail_batch_engine(flags: Registry) -> WeightedGuardrailBatchEngine:
    return WeightedGuardrailBatchEngine(
        steps=[PercentWeightedGuardrailBatchAdjuster(percent=0.9), TieredWeightedGuardrailBatchAdjuster(bounds=[3483.0, 7034.0], rates=[1.03, 1.0]), CapWeightedGuardrailBatchAdjuster(cap=46088.0), FlaggedWeightedGuardrailBatchAdjuster(flags=flags, flag="weighted-guardrail-batch-scheduled", percent=-0.9), MinimumWeightedGuardrailBatchAdjuster(minimum=21.5), WeightedGuardrailBatchAccuracyOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=0.6,
        ceiling=51606.5,
    )


@dataclass
class WeightedGuardrailBatchView:
    """How screens and exports show a weighted guardrail batch."""

    code: str
    title_text: str
    drift_text: str
    accuracy_text: str
    partition_text: str
    created_at_text: str
    checksum: str
    maximum_text: str
    version: str
    column_text: str
    sequence: str
    status_label: str


def to_weighted_guardrail_batch_view(item: WeightedGuardrailBatch) -> WeightedGuardrailBatchView:
    return WeightedGuardrailBatchView(
        code=truncate(item.code, 40),
        title_text=item.title,
        drift_text=format(item.drift, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        partition_text=item.partition,
        created_at_text=str(item.created_at),
        checksum=item.checksum,
        maximum_text=format(item.maximum, ".2f"),
        version=str(item.version),
        column_text=item.column,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_guardrail_batch_views(items: list[WeightedGuardrailBatch]) -> list[WeightedGuardrailBatchView]:
    views: list[WeightedGuardrailBatchView] = []
    for item in items:
        views.append(to_weighted_guardrail_batch_view(item))
    return views


def sum_weighted_guardrail_batch_view(view: WeightedGuardrailBatchView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_drift + parsed_accuracy + float(parsed_created_at)


@dataclass
class WeightedGuardrailBatchReport:
    """Totals of weighted guardrail batches by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_guardrail_batch_report(
    title: str,
    items: list[WeightedGuardrailBatch],
    clock: Clock,
) -> WeightedGuardrailBatchReport:
    groups: dict[str, list[WeightedGuardrailBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGuardrailBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return WeightedGuardrailBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_guardrail_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-guardrail-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_guardrail_batch_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
