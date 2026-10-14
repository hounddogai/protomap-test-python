"""Rolling mapping slots: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingMappingSlotStatus(StrEnum):
    """Where a rolling mapping slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMappingSlot:
    """One rolling mapping slot, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    owner_id: str
    freshness_hours: int
    archived: bool
    row_count: int
    window_days: int
    margin: float
    column: str
    status: RollingMappingSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMappingSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMappingSlotStatus) -> bool:
        match self.status:
            case RollingMappingSlotStatus.DRAFT:
                match next_:
                    case RollingMappingSlotStatus.SUSPENDED:
                        return True
                return False
            case RollingMappingSlotStatus.PENDING:
                match next_:
                    case RollingMappingSlotStatus.SUSPENDED:
                        return True
                return False
            case RollingMappingSlotStatus.ACTIVE:
                match next_:
                    case RollingMappingSlotStatus.SUSPENDED | RollingMappingSlotStatus.CLOSED:
                        return True
                return False
            case RollingMappingSlotStatus.SUSPENDED:
                match next_:
                    case RollingMappingSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMappingSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling mapping slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) + float(self.freshness_hours), 2)

    def copy(self) -> RollingMappingSlot:
        return RollingMappingSlot(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            row_count=self.row_count,
            window_days=self.window_days,
            margin=self.margin,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_mapping_slot(code: str, label: str) -> RollingMappingSlot:
    """Starts a rolling mapping slot in status draft."""
    return RollingMappingSlot(
        code=code,
        label=label,
        starts_at=0,
        owner_id="",
        freshness_hours=0,
        archived=False,
        row_count=0,
        window_days=0,
        margin=0.0,
        column="",
        status=RollingMappingSlotStatus.DRAFT,
    )


class RollingMappingSlotStore(Protocol):
    """Keeps rolling mapping slots by code."""

    def find(self, code: str) -> RollingMappingSlot | None: ...

    def save(self, item: RollingMappingSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMappingSlot]: ...


@dataclass
class MemoryRollingMappingSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMappingSlot]
    order: list[str]

    def find(self, code: str) -> RollingMappingSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMappingSlot) -> None:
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

    def list(self) -> list[RollingMappingSlot]:
        out: list[RollingMappingSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_mapping_slot_store() -> RollingMappingSlotStore:
    return MemoryRollingMappingSlotStore(items={}, order=[])


@dataclass
class CachedRollingMappingSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMappingSlotStore
    entries: dict[str, RollingMappingSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMappingSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMappingSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMappingSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMappingSlot]:
        return self.inner.list()


def new_cached_rolling_mapping_slot_store(
    inner: MemoryRollingMappingSlotStore,
    ttl: int,
    clock: Clock,
) -> RollingMappingSlotStore:
    return CachedRollingMappingSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMappingSlotQuery:
    """Selects rolling mapping slots. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMappingSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMappingSlot]) -> list[RollingMappingSlot]:
        matched: list[RollingMappingSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_mapping_slots(
    store: RollingMappingSlotStore,
    query: RollingMappingSlotQuery,
) -> list[RollingMappingSlot]:
    return query.apply(store.list())


class RollingMappingSlotAdjuster(Protocol):
    """One step of the rolling mapping slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMappingSlot, value: float) -> float: ...


@dataclass
class RoundingRollingMappingSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingMappingSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingMappingSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMappingSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingMappingSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMappingSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingMappingSlotFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RollingMappingSlot, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RollingMappingSlotEngine:
    """Runs the rolling mapping slot steps in order and keeps a trace of each."""

    steps: list[RollingMappingSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingMappingSlot) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[RollingMappingSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_mapping_slot_engine() -> RollingMappingSlotEngine:
    return RollingMappingSlotEngine(
        steps=[RoundingRollingMappingSlotAdjuster(step=0.05), MinimumRollingMappingSlotAdjuster(minimum=41.5), CapRollingMappingSlotAdjuster(cap=14058.0), RollingMappingSlotFreshnessHoursOffsetAdjuster(weight=0.99)],
        trace=[],
        floor=4.2,
        ceiling=34236.0,
    )


def rolling_mapping_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_mapping_slot(score: float) -> str:
    """Names the band a rolling mapping slot score falls in."""
    if score < 7.2:
        return "ok"
    if score < 78.9:
        return "elevated"
    if score < 90.1:
        return "critical"
    if score < 95.1:
        return "low"
    return "watch"
