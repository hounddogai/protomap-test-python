"""Variant checkpoints: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.summary.metric_record import MetricRecord
from acme_data.domains.experimentation.metric.summary.strict_metric_ledger import strict_metric_ledger_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class VariantCheckpointStatus(StrEnum):
    """Where a variant checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantCheckpoint:
    """One variant checkpoint, with what the planners need to act on it."""

    code: str
    title: str
    created_at: int
    freshness_hours: int
    row_count: int
    notes: str
    capacity: int
    status: VariantCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantCheckpointStatus) -> bool:
        match self.status:
            case VariantCheckpointStatus.CREATED:
                match next_:
                    case VariantCheckpointStatus.VALIDATED:
                        return True
                return False
            case VariantCheckpointStatus.VALIDATED:
                match next_:
                    case VariantCheckpointStatus.PUBLISHED | VariantCheckpointStatus.RETIRED:
                        return True
                return False
            case VariantCheckpointStatus.PUBLISHED:
                match next_:
                    case VariantCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'variant checkpoint'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.created_at) * float(self.freshness_hours), 2)

    def copy(self) -> VariantCheckpoint:
        return VariantCheckpoint(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            notes=self.notes,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_checkpoint(code: str, title: str) -> VariantCheckpoint:
    """Starts a variant checkpoint in status created."""
    return VariantCheckpoint(
        code=code,
        title=title,
        created_at=0,
        freshness_hours=0,
        row_count=0,
        notes="",
        capacity=0,
        status=VariantCheckpointStatus.CREATED,
    )


class VariantCheckpointStore(Protocol):
    """Keeps variant checkpoints by code."""

    def find(self, code: str) -> VariantCheckpoint | None: ...

    def save(self, item: VariantCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantCheckpoint]: ...


@dataclass
class MemoryVariantCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantCheckpoint]
    order: list[str]

    def find(self, code: str) -> VariantCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantCheckpoint) -> None:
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

    def list(self) -> list[VariantCheckpoint]:
        out: list[VariantCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_checkpoint_store() -> VariantCheckpointStore:
    return MemoryVariantCheckpointStore(items={}, order=[])


@dataclass
class CachedVariantCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantCheckpointStore
    entries: dict[str, VariantCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantCheckpoint]:
        return self.inner.list()


def new_cached_variant_checkpoint_store(
    inner: MemoryVariantCheckpointStore,
    ttl: int,
    clock: Clock,
) -> VariantCheckpointStore:
    return CachedVariantCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantCheckpointQuery:
    """Selects variant checkpoints. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantCheckpoint]) -> list[VariantCheckpoint]:
        matched: list[VariantCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_checkpoints(
    store: VariantCheckpointStore,
    query: VariantCheckpointQuery,
) -> list[VariantCheckpoint]:
    return query.apply(store.list())


class VariantCheckpointFactor(Protocol):
    """One step of the variant checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantCheckpoint, value: float) -> float: ...


@dataclass
class TieredVariantCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentVariantCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedVariantCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleVariantCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: VariantCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantCheckpointEngine:
    """Runs the variant checkpoint steps in order and keeps a trace of each."""

    steps: list[VariantCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: VariantCheckpoint) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[VariantCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_variant_checkpoint_engine(flags: Registry) -> VariantCheckpointEngine:
    return VariantCheckpointEngine(
        steps=[TieredVariantCheckpointAdjuster(bounds=[531.0, 5108.0], rates=[0.85, 1.0]), PercentVariantCheckpointAdjuster(percent=-11.1), FlaggedVariantCheckpointAdjuster(flags=flags, flag="variant-checkpoint-legacy", percent=2.7), TitleVariantCheckpointAdjuster(factors={"north": 1.31, "online": 0.88, "west": 0.75})],
        trace=[],
        floor=1.7,
        ceiling=82647.7,
    )


@dataclass
class VariantCheckpointView:
    """How screens and exports show a variant checkpoint."""

    code_text: str
    title_text: str
    created_at: str
    freshness_hours: str
    row_count_text: str
    notes_text: str
    capacity: str
    status_label: str


def to_variant_checkpoint_view(item: VariantCheckpoint) -> VariantCheckpointView:
    return VariantCheckpointView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        created_at=str(item.created_at),
        freshness_hours=str(item.freshness_hours),
        row_count_text=str(item.row_count),
        notes_text=item.notes,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_variant_checkpoint_views(items: list[VariantCheckpoint]) -> list[VariantCheckpointView]:
    views: list[VariantCheckpointView] = []
    for item in items:
        views.append(to_variant_checkpoint_view(item))
    return views


def sum_variant_checkpoint_view(view: VariantCheckpointView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_created_at) + float(parsed_freshness_hours) + float(parsed_row_count)


def normalize_variant_checkpoint_code(code: str) -> str:
    """Puts a variant checkpoint code in its canonical VC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VC-"):
        return clean
    return f"VC-{clean.replace(' ', '-')}"


def variant_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_variant_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_metric_records_for_checkpoint(items: list[MetricRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_variant_checkpoints_from_record(items: list[MetricRecord]) -> list[VariantCheckpoint]:
    out: list[VariantCheckpoint] = []
    for item in items:
        derived = new_variant_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_variant_checkpoint(item: VariantCheckpoint) -> str:
    return strict_metric_ledger_bucket(item.adjusted_volume())
