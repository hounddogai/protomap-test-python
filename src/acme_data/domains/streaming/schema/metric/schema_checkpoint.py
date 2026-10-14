"""Schema checkpoints: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaCheckpointStatus(StrEnum):
    """Where a schema checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaCheckpoint:
    """The record of a schema checkpoint and its current status."""

    code: str
    label: str
    watermark: int
    ratio: float
    batch_size: int
    amount: float
    contact_email: str
    null_ratio: float
    visible: bool
    dataset_id: str
    status: SchemaCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaCheckpointStatus) -> bool:
        match self.status:
            case SchemaCheckpointStatus.DRAFT:
                match next_:
                    case SchemaCheckpointStatus.ACTIVE | SchemaCheckpointStatus.CLOSED:
                        return True
                return False
            case SchemaCheckpointStatus.PENDING:
                return next_ == SchemaCheckpointStatus.ACTIVE
            case SchemaCheckpointStatus.ACTIVE:
                return next_ == SchemaCheckpointStatus.SUSPENDED or next_ == SchemaCheckpointStatus.CLOSED
            case SchemaCheckpointStatus.SUSPENDED:
                return next_ == SchemaCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: SchemaCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema checkpoint'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ratio * float(self.watermark), 2)

    def copy(self) -> SchemaCheckpoint:
        return SchemaCheckpoint(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            ratio=self.ratio,
            batch_size=self.batch_size,
            amount=self.amount,
            contact_email=self.contact_email,
            null_ratio=self.null_ratio,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_checkpoint(code: str, label: str) -> SchemaCheckpoint:
    """Starts a schema checkpoint in status draft."""
    return SchemaCheckpoint(
        code=code,
        label=label,
        watermark=0,
        ratio=0.0,
        batch_size=0,
        amount=0.0,
        contact_email="",
        null_ratio=0.0,
        visible=False,
        dataset_id="",
        status=SchemaCheckpointStatus.DRAFT,
    )


class SchemaCheckpointStore(Protocol):
    """Keeps schema checkpoints by code."""

    def find(self, code: str) -> SchemaCheckpoint | None: ...

    def save(self, item: SchemaCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaCheckpoint]: ...


@dataclass
class MemorySchemaCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaCheckpoint]
    order: list[str]

    def find(self, code: str) -> SchemaCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaCheckpoint) -> None:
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

    def list(self) -> list[SchemaCheckpoint]:
        out: list[SchemaCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_checkpoint_store() -> SchemaCheckpointStore:
    return MemorySchemaCheckpointStore(items={}, order=[])


@dataclass
class CachedSchemaCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaCheckpointStore
    entries: dict[str, SchemaCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaCheckpoint]:
        return self.inner.list()


def new_cached_schema_checkpoint_store(
    inner: MemorySchemaCheckpointStore,
    ttl: int,
    clock: Clock,
) -> SchemaCheckpointStore:
    return CachedSchemaCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaCheckpointQuery:
    """Selects schema checkpoints. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaCheckpoint]) -> list[SchemaCheckpoint]:
        matched: list[SchemaCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_checkpoints(store: SchemaCheckpointStore, query: SchemaCheckpointQuery) -> list[SchemaCheckpoint]:
    return query.apply(store.list())


class SchemaCheckpointStep(Protocol):
    """One step of the schema checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaCheckpoint, value: float) -> float: ...


@dataclass
class LabelSchemaCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSchemaCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSchemaCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSchemaCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaCheckpointBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class PercentSchemaCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaCheckpointEngine:
    """Runs the schema checkpoint steps in order and keeps a trace of each."""

    steps: list[SchemaCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaCheckpoint) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_checkpoint_engine(flags: Registry) -> SchemaCheckpointEngine:
    return SchemaCheckpointEngine(
        steps=[LabelSchemaCheckpointAdjuster(factors={"west": 0.85, "east": 1.12, "north": 0.79}), RoundingSchemaCheckpointAdjuster(step=0.1), TieredSchemaCheckpointAdjuster(bounds=[5231.0, 5745.0, 6795.0], rates=[1.05, 1.15, 1.08]), FlaggedSchemaCheckpointAdjuster(flags=flags, flag="schema-checkpoint-weighted", percent=-4.2), SchemaCheckpointBatchSizeOffsetAdjuster(weight=0.24), PercentSchemaCheckpointAdjuster(percent=15.4)],
        trace=[],
        floor=4.6,
        ceiling=75288.5,
    )


@dataclass
class SchemaCheckpointReport:
    """Totals of schema checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_schema_checkpoint_report(
    title: str,
    items: list[SchemaCheckpoint],
    clock: Clock,
) -> SchemaCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return SchemaCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schema_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schema_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def schema_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def schema_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
