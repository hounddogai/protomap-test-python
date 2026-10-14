"""Scheduled cursor slots: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.tier.adaptive_mapping_tier import AdaptiveMappingTier
from acme_data.domains.ingestion.mapping.tier.global_mapping_profile import classify_global_mapping_profile
from acme_data.domains.ingestion.sync_run.tier.default_sync_run_policy import normalize_default_sync_run_policy_code
from acme_data.domains.ingestion.sync_run.tier.scheduled_sync_run_tier import ScheduledSyncRunTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCursorSlotStatus(StrEnum):
    """Where a scheduled cursor slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledCursorSlot:
    """A scheduled cursor slot. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    discount: float
    ceiling: float
    status: ScheduledCursorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorSlotStatus) -> bool:
        match self.status:
            case ScheduledCursorSlotStatus.PROPOSED:
                match next_:
                    case ScheduledCursorSlotStatus.APPROVED:
                        return True
                return False
            case ScheduledCursorSlotStatus.APPROVED:
                match next_:
                    case ScheduledCursorSlotStatus.REJECTED | ScheduledCursorSlotStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledCursorSlotStatus.REJECTED:
                match next_:
                    case ScheduledCursorSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCursorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.discount + self.ceiling, 2)

    def copy(self) -> ScheduledCursorSlot:
        return ScheduledCursorSlot(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            discount=self.discount,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_cursor_slot(code: str, name: str) -> ScheduledCursorSlot:
    """Starts a scheduled cursor slot in status proposed."""
    return ScheduledCursorSlot(
        code=code,
        name=name,
        freshness_hours=0,
        discount=0.0,
        ceiling=0.0,
        status=ScheduledCursorSlotStatus.PROPOSED,
    )


class ScheduledCursorSlotStore(Protocol):
    """Keeps scheduled cursor slots by code."""

    def find(self, code: str) -> ScheduledCursorSlot | None: ...

    def save(self, item: ScheduledCursorSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCursorSlot]: ...


@dataclass
class MemoryScheduledCursorSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCursorSlot]
    order: list[str]

    def find(self, code: str) -> ScheduledCursorSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCursorSlot) -> None:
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

    def list(self) -> list[ScheduledCursorSlot]:
        out: list[ScheduledCursorSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cursor_slot_store() -> ScheduledCursorSlotStore:
    return MemoryScheduledCursorSlotStore(items={}, order=[])


@dataclass
class CachedScheduledCursorSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCursorSlotStore
    entries: dict[str, ScheduledCursorSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCursorSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCursorSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCursorSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCursorSlot]:
        return self.inner.list()


def new_cached_scheduled_cursor_slot_store(
    inner: MemoryScheduledCursorSlotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCursorSlotStore:
    return CachedScheduledCursorSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCursorSlotQuery:
    """Selects scheduled cursor slots. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCursorSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCursorSlot]) -> list[ScheduledCursorSlot]:
        matched: list[ScheduledCursorSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cursor_slots(
    store: ScheduledCursorSlotStore,
    query: ScheduledCursorSlotQuery,
) -> list[ScheduledCursorSlot]:
    return query.apply(store.list())


class ScheduledCursorSlotModifier(Protocol):
    """One step of the scheduled cursor slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCursorSlot, value: float) -> float: ...


@dataclass
class FlaggedScheduledCursorSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCursorSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledCursorSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCursorSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledCursorSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCursorSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledCursorSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCursorSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledCursorSlotEngine:
    """Runs the scheduled cursor slot steps in order and keeps a trace of each."""

    steps: list[ScheduledCursorSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledCursorSlot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCursorSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_cursor_slot_engine(flags: Registry) -> ScheduledCursorSlotEngine:
    return ScheduledCursorSlotEngine(
        steps=[FlaggedScheduledCursorSlotAdjuster(flags=flags, flag="scheduled-cursor-slot-batched", percent=2.6), MinimumScheduledCursorSlotAdjuster(minimum=14.6), TieredScheduledCursorSlotAdjuster(bounds=[606.0, 1034.0, 5676.0, 9403.0], rates=[0.94, 0.82, 1.08, 1.09]), PercentScheduledCursorSlotAdjuster(percent=8.5)],
        trace=[],
        floor=4.5,
        ceiling=59831.0,
    )


@dataclass
class ScheduledCursorSlotView:
    """How screens and exports show a scheduled cursor slot."""

    code_text: str
    name: str
    freshness_hours: str
    discount: str
    ceiling_text: str
    status_label: str


def to_scheduled_cursor_slot_view(item: ScheduledCursorSlot) -> ScheduledCursorSlotView:
    return ScheduledCursorSlotView(
        code_text=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        discount=format(item.discount, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cursor_slot_views(items: list[ScheduledCursorSlot]) -> list[ScheduledCursorSlotView]:
    views: list[ScheduledCursorSlotView] = []
    for item in items:
        views.append(to_scheduled_cursor_slot_view(item))
    return views


def sum_scheduled_cursor_slot_view(view: ScheduledCursorSlotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_discount = float(view.discount)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_freshness_hours) + parsed_discount + parsed_ceiling


def scheduled_cursor_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_scheduled_cursor_slot_code(code: str) -> str:
    """Puts a scheduled cursor slot code in its canonical SCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCS-"):
        return clean
    return f"SCS-{clean.replace(' ', '-')}"


def scheduled_cursor_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_scheduled_cursor_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cursor-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_mapping_tiers_for_slot(items: list[AdaptiveMappingTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_cursor_slots_from_tier(items: list[AdaptiveMappingTier]) -> list[ScheduledCursorSlot]:
    out: list[ScheduledCursorSlot] = []
    for item in items:
        derived = new_scheduled_cursor_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_cursor_slot(item: ScheduledCursorSlot) -> str:
    return classify_global_mapping_profile(item.projected_volume())


def summarize_scheduled_sync_run_tiers_for_slot(items: list[ScheduledSyncRunTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_cursor_slots_from_tier_extra(items: list[ScheduledSyncRunTier]) -> list[ScheduledCursorSlot]:
    out: list[ScheduledCursorSlot] = []
    for item in items:
        derived = new_scheduled_cursor_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_scheduled_cursor_slot_extra(item: ScheduledCursorSlot) -> str:
    return normalize_default_sync_run_policy_code(item.code)
