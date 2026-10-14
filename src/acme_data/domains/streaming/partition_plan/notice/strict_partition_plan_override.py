"""Strict partition plan overrides: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.ledger.partition_plan_ledger import partition_plan_ledger_bucket
from acme_data.domains.streaming.partition_plan.ledger.tiered_partition_plan_bundle import TieredPartitionPlanBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class StrictPartitionPlanOverrideStatus(StrEnum):
    """Where a strict partition plan override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictPartitionPlanOverride:
    """A strict partition plan override. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    version: int
    source: str
    locale: str
    status: StrictPartitionPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictPartitionPlanOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictPartitionPlanOverrideStatus) -> bool:
        match self.status:
            case StrictPartitionPlanOverrideStatus.PLANNED:
                match next_:
                    case StrictPartitionPlanOverrideStatus.SCHEDULED:
                        return True
                return False
            case StrictPartitionPlanOverrideStatus.SCHEDULED:
                match next_:
                    case StrictPartitionPlanOverrideStatus.IN_PROGRESS | StrictPartitionPlanOverrideStatus.CANCELLED:
                        return True
                return False
            case StrictPartitionPlanOverrideStatus.IN_PROGRESS:
                match next_:
                    case StrictPartitionPlanOverrideStatus.CANCELLED:
                        return True
                return False
            case StrictPartitionPlanOverrideStatus.COMPLETED:
                return next_ == StrictPartitionPlanOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: StrictPartitionPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict partition plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.version) + self.sample_rate, 2)

    def copy(self) -> StrictPartitionPlanOverride:
        return StrictPartitionPlanOverride(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            version=self.version,
            source=self.source,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_partition_plan_override(code: str, label: str) -> StrictPartitionPlanOverride:
    """Starts a strict partition plan override in status planned."""
    return StrictPartitionPlanOverride(
        code=code,
        label=label,
        sample_rate=0.0,
        version=0,
        source="",
        locale="",
        status=StrictPartitionPlanOverrideStatus.PLANNED,
    )


class StrictPartitionPlanOverrideStore(Protocol):
    """Keeps strict partition plan overrides by code."""

    def find(self, code: str) -> StrictPartitionPlanOverride | None: ...

    def save(self, item: StrictPartitionPlanOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictPartitionPlanOverride]: ...


@dataclass
class MemoryStrictPartitionPlanOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictPartitionPlanOverride]
    order: list[str]

    def find(self, code: str) -> StrictPartitionPlanOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictPartitionPlanOverride) -> None:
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

    def list(self) -> list[StrictPartitionPlanOverride]:
        out: list[StrictPartitionPlanOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_partition_plan_override_store() -> StrictPartitionPlanOverrideStore:
    return MemoryStrictPartitionPlanOverrideStore(items={}, order=[])


@dataclass
class CachedStrictPartitionPlanOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictPartitionPlanOverrideStore
    entries: dict[str, StrictPartitionPlanOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictPartitionPlanOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictPartitionPlanOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictPartitionPlanOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictPartitionPlanOverride]:
        return self.inner.list()


def new_cached_strict_partition_plan_override_store(
    inner: MemoryStrictPartitionPlanOverrideStore,
    ttl: int,
    clock: Clock,
) -> StrictPartitionPlanOverrideStore:
    return CachedStrictPartitionPlanOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictPartitionPlanOverrideQuery:
    """Selects strict partition plan overrides. Empty fields match all."""

    source: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictPartitionPlanOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictPartitionPlanOverride]) -> list[StrictPartitionPlanOverride]:
        matched: list[StrictPartitionPlanOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_partition_plan_overrides(
    store: StrictPartitionPlanOverrideStore,
    query: StrictPartitionPlanOverrideQuery,
) -> list[StrictPartitionPlanOverride]:
    return query.apply(store.list())


class StrictPartitionPlanOverrideModifier(Protocol):
    """One step of the strict partition plan override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictPartitionPlanOverride, value: float) -> float: ...


@dataclass
class StrictPartitionPlanOverrideVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: StrictPartitionPlanOverride, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumStrictPartitionPlanOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictPartitionPlanOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SourceStrictPartitionPlanOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictPartitionPlanOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictPartitionPlanOverrideEngine:
    """Runs the strict partition plan override steps in order and keeps a trace of each."""

    steps: list[StrictPartitionPlanOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictPartitionPlanOverride) -> float:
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

    def evaluate_all(self, items: list[StrictPartitionPlanOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_partition_plan_override_engine() -> StrictPartitionPlanOverrideEngine:
    return StrictPartitionPlanOverrideEngine(
        steps=[StrictPartitionPlanOverrideVersionOffsetAdjuster(weight=1.4), MinimumStrictPartitionPlanOverrideAdjuster(minimum=37.6), SourceStrictPartitionPlanOverrideAdjuster(factors={"south": 0.75, "west": 0.79})],
        trace=[],
        floor=4.0,
        ceiling=17088.5,
    )


def strict_partition_plan_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_strict_partition_plan_override_code(code: str) -> str:
    """Puts a strict partition plan override code in its canonical SPPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPPO-"):
        return clean
    return f"SPPO-{clean.replace(' ', '-')}"


def classify_strict_partition_plan_override(score: float) -> str:
    """Names the band a strict partition plan override score falls in."""
    if score < 45.7:
        return "ok"
    if score < 88.0:
        return "minimal"
    return "critical"


def summarize_tiered_partition_plan_bundles_for_override(
    items: list[TieredPartitionPlanBundle],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_partition_plan_overrides_from_bundle(
    items: list[TieredPartitionPlanBundle],
) -> list[StrictPartitionPlanOverride]:
    out: list[StrictPartitionPlanOverride] = []
    for item in items:
        derived = new_strict_partition_plan_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_strict_partition_plan_override(item: StrictPartitionPlanOverride) -> str:
    return partition_plan_ledger_bucket(item.adjusted_volume())
