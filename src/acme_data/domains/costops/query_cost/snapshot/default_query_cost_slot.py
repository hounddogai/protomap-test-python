"""Default query cost slots: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.agreement.warehouse_credit_agreement import (
    WarehouseCreditAgreement,
    classify_warehouse_credit_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultQueryCostSlotStatus(StrEnum):
    """Where a default query cost slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultQueryCostSlot:
    """A default query cost slot. Its code is unique within a tenant."""

    code: str
    label: str
    ends_at: int
    window_days: int
    active: bool
    schema_version: int
    sequence: int
    freshness_hours: int
    description: str
    expires_at: int
    status: DefaultQueryCostSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryCostSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryCostSlotStatus) -> bool:
        match self.status:
            case DefaultQueryCostSlotStatus.PLANNED:
                return next_ == DefaultQueryCostSlotStatus.IN_PROGRESS or next_ == DefaultQueryCostSlotStatus.COMPLETED
            case DefaultQueryCostSlotStatus.SCHEDULED:
                match next_:
                    case DefaultQueryCostSlotStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultQueryCostSlotStatus.IN_PROGRESS:
                return next_ == DefaultQueryCostSlotStatus.COMPLETED or next_ == DefaultQueryCostSlotStatus.CANCELLED
            case DefaultQueryCostSlotStatus.COMPLETED:
                return next_ == DefaultQueryCostSlotStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultQueryCostSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query cost slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) * float(self.schema_version), 2)

    def copy(self) -> DefaultQueryCostSlot:
        return DefaultQueryCostSlot(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            window_days=self.window_days,
            active=self.active,
            schema_version=self.schema_version,
            sequence=self.sequence,
            freshness_hours=self.freshness_hours,
            description=self.description,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_query_cost_slot(code: str, label: str) -> DefaultQueryCostSlot:
    """Starts a default query cost slot in status planned."""
    return DefaultQueryCostSlot(
        code=code,
        label=label,
        ends_at=0,
        window_days=0,
        active=False,
        schema_version=0,
        sequence=0,
        freshness_hours=0,
        description="",
        expires_at=0,
        status=DefaultQueryCostSlotStatus.PLANNED,
    )


class DefaultQueryCostSlotStore(Protocol):
    """Keeps default query cost slots by code."""

    def find(self, code: str) -> DefaultQueryCostSlot | None: ...

    def save(self, item: DefaultQueryCostSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultQueryCostSlot]: ...


@dataclass
class MemoryDefaultQueryCostSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultQueryCostSlot]
    order: list[str]

    def find(self, code: str) -> DefaultQueryCostSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultQueryCostSlot) -> None:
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

    def list(self) -> list[DefaultQueryCostSlot]:
        out: list[DefaultQueryCostSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_query_cost_slot_store() -> DefaultQueryCostSlotStore:
    return MemoryDefaultQueryCostSlotStore(items={}, order=[])


@dataclass
class CachedDefaultQueryCostSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultQueryCostSlotStore
    entries: dict[str, DefaultQueryCostSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultQueryCostSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultQueryCostSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultQueryCostSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultQueryCostSlot]:
        return self.inner.list()


def new_cached_default_query_cost_slot_store(
    inner: MemoryDefaultQueryCostSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultQueryCostSlotStore:
    return CachedDefaultQueryCostSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultQueryCostSlotQuery:
    """Selects default query cost slots. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultQueryCostSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultQueryCostSlot]) -> list[DefaultQueryCostSlot]:
        matched: list[DefaultQueryCostSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_query_cost_slots(
    store: DefaultQueryCostSlotStore,
    query: DefaultQueryCostSlotQuery,
) -> list[DefaultQueryCostSlot]:
    return query.apply(store.list())


class DefaultQueryCostSlotModifier(Protocol):
    """One step of the default query cost slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryCostSlot, value: float) -> float: ...


@dataclass
class LabelDefaultQueryCostSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultQueryCostSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultQueryCostSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryCostSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultQueryCostSlotExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DefaultQueryCostSlot, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class DefaultQueryCostSlotEngine:
    """Runs the default query cost slot steps in order and keeps a trace of each."""

    steps: list[DefaultQueryCostSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultQueryCostSlot) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[DefaultQueryCostSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_query_cost_slot_engine() -> DefaultQueryCostSlotEngine:
    return DefaultQueryCostSlotEngine(
        steps=[LabelDefaultQueryCostSlotAdjuster(factors={"north": 1.28, "east": 1.35, "west": 1.38}), RoundingDefaultQueryCostSlotAdjuster(step=5.0), DefaultQueryCostSlotExpiresAtOffsetAdjuster(weight=1.18)],
        trace=[],
        floor=4.4,
        ceiling=39805.4,
    )


@dataclass
class DefaultQueryCostSlotView:
    """How screens and exports show a default query cost slot."""

    code: str
    label_text: str
    ends_at_text: str
    window_days: str
    active: str
    schema_version: str
    sequence: str
    freshness_hours: str
    description: str
    expires_at: str
    status_label: str


def to_default_query_cost_slot_view(item: DefaultQueryCostSlot) -> DefaultQueryCostSlotView:
    return DefaultQueryCostSlotView(
        code=item.code,
        label_text=item.label,
        ends_at_text=str(item.ends_at),
        window_days=str(item.window_days),
        active=f"{item.active}",
        schema_version=str(item.schema_version),
        sequence=str(item.sequence),
        freshness_hours=str(item.freshness_hours),
        description=item.description,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_cost_slot_views(items: list[DefaultQueryCostSlot]) -> list[DefaultQueryCostSlotView]:
    views: list[DefaultQueryCostSlotView] = []
    for item in items:
        views.append(to_default_query_cost_slot_view(item))
    return views


def sum_default_query_cost_slot_view(view: DefaultQueryCostSlotView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_window_days = int(view.window_days)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_ends_at) + float(parsed_window_days) + float(parsed_schema_version)


def probe_default_query_cost_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-cost-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_query_cost_slot_code(code: str) -> str:
    """Puts a default query cost slot code in its canonical DQCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQCS-"):
        return clean
    return f"DQCS-{clean.replace(' ', '-')}"


def default_query_cost_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_warehouse_credit_agreements_for_slot(items: list[WarehouseCreditAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_default_query_cost_slots_from_agreement(
    items: list[WarehouseCreditAgreement],
) -> list[DefaultQueryCostSlot]:
    out: list[DefaultQueryCostSlot] = []
    for item in items:
        derived = new_default_query_cost_slot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_default_query_cost_slot(item: DefaultQueryCostSlot) -> str:
    return classify_warehouse_credit_agreement(item.adjusted_total())
