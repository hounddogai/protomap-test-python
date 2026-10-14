"""Primary measure checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_segment.global_cache_entry_segment import GlobalCacheEntrySegment
from acme_data.domains.semantic.cache_entry.entry_segment.weighted_cache_entry_milestone import (
    weighted_cache_entry_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryMeasureCheckpointStatus(StrEnum):
    """Where a primary measure checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryMeasureCheckpoint:
    """A primary measure checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    schema_version: int
    revision: int
    starts_at: int
    weight: float
    quantity: int
    name: str
    capacity: int
    external_ref: str
    status: PrimaryMeasureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMeasureCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMeasureCheckpointStatus) -> bool:
        match self.status:
            case PrimaryMeasureCheckpointStatus.IDLE:
                return next_ == PrimaryMeasureCheckpointStatus.STOPPED
            case PrimaryMeasureCheckpointStatus.WARMING:
                return next_ == PrimaryMeasureCheckpointStatus.READY or next_ == PrimaryMeasureCheckpointStatus.DRAINING
            case PrimaryMeasureCheckpointStatus.READY:
                match next_:
                    case PrimaryMeasureCheckpointStatus.DRAINING | PrimaryMeasureCheckpointStatus.STOPPED:
                        return True
                return False
            case PrimaryMeasureCheckpointStatus.DRAINING:
                match next_:
                    case PrimaryMeasureCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMeasureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary measure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.schema_version) * self.weight, 2)

    def copy(self) -> PrimaryMeasureCheckpoint:
        return PrimaryMeasureCheckpoint(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            schema_version=self.schema_version,
            revision=self.revision,
            starts_at=self.starts_at,
            weight=self.weight,
            quantity=self.quantity,
            name=self.name,
            capacity=self.capacity,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_measure_checkpoint(code: str, label: str) -> PrimaryMeasureCheckpoint:
    """Starts a primary measure checkpoint in status idle."""
    return PrimaryMeasureCheckpoint(
        code=code,
        label=label,
        attempts=0,
        schema_version=0,
        revision=0,
        starts_at=0,
        weight=0.0,
        quantity=0,
        name="",
        capacity=0,
        external_ref="",
        status=PrimaryMeasureCheckpointStatus.IDLE,
    )


class PrimaryMeasureCheckpointRule(Protocol):
    """A rule a primary measure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMeasureCheckpoint) -> list[str]: ...


@dataclass
class PrimaryMeasureCheckpointAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMeasureCheckpoint) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryMeasureCheckpointRequiredNameRule:
    message: str

    def check(self, item: PrimaryMeasureCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMeasureCheckpointExternalRefLengthRule:
    max_length: int

    def check(self, item: PrimaryMeasureCheckpoint) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMeasureCheckpointValidator:
    """Runs every rule of a primary measure checkpoint."""

    rules: list[PrimaryMeasureCheckpointRule]

    def validate(self, item: PrimaryMeasureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMeasureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMeasureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_measure_checkpoint_validator() -> PrimaryMeasureCheckpointValidator:
    return PrimaryMeasureCheckpointValidator(
        rules=[PrimaryMeasureCheckpointAttemptsRangeRule(min=80, max=1000), PrimaryMeasureCheckpointRequiredNameRule(message="primary measure checkpoint needs this field"), PrimaryMeasureCheckpointExternalRefLengthRule(max_length=120)],
    )


class PrimaryMeasureCheckpointStore(Protocol):
    """Keeps primary measure checkpoints by code."""

    def find(self, code: str) -> PrimaryMeasureCheckpoint | None: ...

    def save(self, item: PrimaryMeasureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMeasureCheckpoint]: ...


@dataclass
class MemoryPrimaryMeasureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMeasureCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryMeasureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMeasureCheckpoint) -> None:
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

    def list(self) -> list[PrimaryMeasureCheckpoint]:
        out: list[PrimaryMeasureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_measure_checkpoint_store() -> PrimaryMeasureCheckpointStore:
    return MemoryPrimaryMeasureCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryMeasureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMeasureCheckpointStore
    entries: dict[str, PrimaryMeasureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMeasureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMeasureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMeasureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMeasureCheckpoint]:
        return self.inner.list()


def new_cached_primary_measure_checkpoint_store(
    inner: MemoryPrimaryMeasureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMeasureCheckpointStore:
    return CachedPrimaryMeasureCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMeasureCheckpointQuery:
    """Selects primary measure checkpoints. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMeasureCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMeasureCheckpoint]) -> list[PrimaryMeasureCheckpoint]:
        matched: list[PrimaryMeasureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_measure_checkpoints(
    store: PrimaryMeasureCheckpointStore,
    query: PrimaryMeasureCheckpointQuery,
) -> list[PrimaryMeasureCheckpoint]:
    return query.apply(store.list())


class PrimaryMeasureCheckpointStep(Protocol):
    """One step of the primary measure checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float: ...


@dataclass
class LabelPrimaryMeasureCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryMeasureCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPrimaryMeasureCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryMeasureCheckpointQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredPrimaryMeasureCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMeasureCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryMeasureCheckpointEngine:
    """Runs the primary measure checkpoint steps in order and keeps a trace of each."""

    steps: list[PrimaryMeasureCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryMeasureCheckpoint) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryMeasureCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_measure_checkpoint_engine(flags: Registry) -> PrimaryMeasureCheckpointEngine:
    return PrimaryMeasureCheckpointEngine(
        steps=[LabelPrimaryMeasureCheckpointAdjuster(factors={"retail": 0.84, "east": 1.27, "south": 1.17}), MinimumPrimaryMeasureCheckpointAdjuster(minimum=37.4), FlaggedPrimaryMeasureCheckpointAdjuster(flags=flags, flag="primary-measure-checkpoint-pending", percent=-8.6), PrimaryMeasureCheckpointQuantityOffsetAdjuster(weight=1.6), TieredPrimaryMeasureCheckpointAdjuster(bounds=[694.0, 2263.0, 3509.0, 9666.0], rates=[0.87, 1.03, 1.03, 1.19])],
        trace=[],
        floor=0.6,
        ceiling=3860.5,
    )


@dataclass
class PrimaryMeasureCheckpointView:
    """How screens and exports show a primary measure checkpoint."""

    code: str
    label_text: str
    attempts: str
    schema_version: str
    revision: str
    starts_at: str
    weight: str
    quantity: str
    name: str
    capacity_text: str
    external_ref: str
    status_label: str


def to_primary_measure_checkpoint_view(item: PrimaryMeasureCheckpoint) -> PrimaryMeasureCheckpointView:
    return PrimaryMeasureCheckpointView(
        code=item.code,
        label_text=item.label,
        attempts=str(item.attempts),
        schema_version=str(item.schema_version),
        revision=str(item.revision),
        starts_at=str(item.starts_at),
        weight=format(item.weight, ".2f"),
        quantity=str(item.quantity),
        name=truncate(item.name, 40),
        capacity_text=str(item.capacity),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_primary_measure_checkpoint_views(
    items: list[PrimaryMeasureCheckpoint],
) -> list[PrimaryMeasureCheckpointView]:
    views: list[PrimaryMeasureCheckpointView] = []
    for item in items:
        views.append(to_primary_measure_checkpoint_view(item))
    return views


def sum_primary_measure_checkpoint_view(view: PrimaryMeasureCheckpointView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_schema_version = int(view.schema_version)
    parsed_revision = int(view.revision)
    return float(parsed_attempts) + float(parsed_schema_version) + float(parsed_revision)


@dataclass
class PrimaryMeasureCheckpointReport:
    """Totals of primary measure checkpoints by label."""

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


def build_primary_measure_checkpoint_report(
    title: str,
    items: list[PrimaryMeasureCheckpoint],
    clock: Clock,
) -> PrimaryMeasureCheckpointReport:
    groups: dict[str, list[PrimaryMeasureCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMeasureCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return PrimaryMeasureCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryMeasureCheckpointManager:
    """Moves primary measure checkpoints through their life cycle and keeps a journal of what it did."""

    store: PrimaryMeasureCheckpointStore
    validator: PrimaryMeasureCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryMeasureCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryMeasureCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryMeasureCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary measure checkpoint {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_measure_checkpoint_manager(
    store: PrimaryMeasureCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryMeasureCheckpointManager:
    return PrimaryMeasureCheckpointManager(
        store=store,
        validator=default_primary_measure_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_measure_checkpoint_engine(flags),
    )


def primary_measure_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_primary_measure_checkpoint_code(code: str) -> str:
    """Puts a primary measure checkpoint code in its canonical PMC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMC-"):
        return clean
    return f"PMC-{clean.replace(' ', '-')}"


def primary_measure_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_cache_entry_segments_for_checkpoint(items: list[GlobalCacheEntrySegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_primary_measure_checkpoints_from_segment(
    items: list[GlobalCacheEntrySegment],
) -> list[PrimaryMeasureCheckpoint]:
    out: list[PrimaryMeasureCheckpoint] = []
    for item in items:
        derived = new_primary_measure_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_primary_measure_checkpoint(item: PrimaryMeasureCheckpoint) -> float:
    return weighted_cache_entry_milestone_weight(5, True)
