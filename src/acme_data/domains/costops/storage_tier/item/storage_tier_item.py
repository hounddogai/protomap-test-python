"""Storage tier items: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.manifests.storage_tier_plan import storage_tier_plan_weight
from acme_data.domains.costops.storage_tier.manifests.storage_tier_slot import StorageTierSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class StorageTierItemStatus(StrEnum):
    """Where a storage tier item is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierItem:
    """A storage tier item. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    pinned: bool
    unit: str
    watermark: int
    region: str
    ceiling: float
    maximum: float
    schema_version: int
    margin: float
    status: StorageTierItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierItemStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierItemStatus) -> bool:
        match self.status:
            case StorageTierItemStatus.IDLE:
                match next_:
                    case StorageTierItemStatus.WARMING | StorageTierItemStatus.READY:
                        return True
                return False
            case StorageTierItemStatus.WARMING:
                match next_:
                    case StorageTierItemStatus.READY | StorageTierItemStatus.STOPPED:
                        return True
                return False
            case StorageTierItemStatus.READY:
                match next_:
                    case StorageTierItemStatus.DRAINING | StorageTierItemStatus.STOPPED:
                        return True
                return False
            case StorageTierItemStatus.DRAINING:
                return next_ == StorageTierItemStatus.STOPPED
        return False

    def move_to(self, next_: StorageTierItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'storage tier item'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.schema_version) + float(self.watermark), 2)

    def copy(self) -> StorageTierItem:
        return StorageTierItem(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            pinned=self.pinned,
            unit=self.unit,
            watermark=self.watermark,
            region=self.region,
            ceiling=self.ceiling,
            maximum=self.maximum,
            schema_version=self.schema_version,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_storage_tier_item(code: str, name: str) -> StorageTierItem:
    """Starts a storage tier item in status idle."""
    return StorageTierItem(
        code=code,
        name=name,
        checksum="",
        pinned=False,
        unit="",
        watermark=0,
        region="",
        ceiling=0.0,
        maximum=0.0,
        schema_version=0,
        margin=0.0,
        status=StorageTierItemStatus.IDLE,
    )


class StorageTierItemStore(Protocol):
    """Keeps storage tier items by code."""

    def find(self, code: str) -> StorageTierItem | None: ...

    def save(self, item: StorageTierItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierItem]: ...


@dataclass
class MemoryStorageTierItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierItem]
    order: list[str]

    def find(self, code: str) -> StorageTierItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierItem) -> None:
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

    def list(self) -> list[StorageTierItem]:
        out: list[StorageTierItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_item_store() -> StorageTierItemStore:
    return MemoryStorageTierItemStore(items={}, order=[])


@dataclass
class CachedStorageTierItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierItemStore
    entries: dict[str, StorageTierItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierItem]:
        return self.inner.list()


def new_cached_storage_tier_item_store(
    inner: MemoryStorageTierItemStore,
    ttl: int,
    clock: Clock,
) -> StorageTierItemStore:
    return CachedStorageTierItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierItemQuery:
    """Selects storage tier items. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierItem) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierItem]) -> list[StorageTierItem]:
        matched: list[StorageTierItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_items(store: StorageTierItemStore, query: StorageTierItemQuery) -> list[StorageTierItem]:
    return query.apply(store.list())


class StorageTierItemAdjuster(Protocol):
    """One step of the storage tier item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierItem, value: float) -> float: ...


@dataclass
class MinimumStorageTierItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierItemCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: StorageTierItem, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TieredStorageTierItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierItemEngine:
    """Runs the storage tier item steps in order and keeps a trace of each."""

    steps: list[StorageTierItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierItem) -> float:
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

    def evaluate_all(self, items: list[StorageTierItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_item_engine() -> StorageTierItemEngine:
    return StorageTierItemEngine(
        steps=[MinimumStorageTierItemAdjuster(minimum=16.1), StorageTierItemCeilingOffsetAdjuster(weight=0.43), TieredStorageTierItemAdjuster(bounds=[2500.0, 2833.0], rates=[0.88, 1.11])],
        trace=[],
        floor=0.8,
        ceiling=12230.4,
    )


@dataclass
class StorageTierItemView:
    """How screens and exports show a storage tier item."""

    code_text: str
    name_text: str
    checksum_text: str
    pinned_text: str
    unit_text: str
    watermark: str
    region: str
    ceiling: str
    maximum_text: str
    schema_version: str
    margin: str
    status_label: str


def to_storage_tier_item_view(item: StorageTierItem) -> StorageTierItemView:
    return StorageTierItemView(
        code_text=truncate(item.code, 80),
        name_text=item.name,
        checksum_text=item.checksum,
        pinned_text=f"{item.pinned}",
        unit_text=item.unit,
        watermark=str(item.watermark),
        region=item.region,
        ceiling=format(item.ceiling, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        schema_version=str(item.schema_version),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_item_views(items: list[StorageTierItem]) -> list[StorageTierItemView]:
    views: list[StorageTierItemView] = []
    for item in items:
        views.append(to_storage_tier_item_view(item))
    return views


def sum_storage_tier_item_view(view: StorageTierItemView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_watermark) + parsed_ceiling + parsed_maximum


def normalize_storage_tier_item_code(code: str) -> str:
    """Puts a storage tier item code in its canonical STI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STI-"):
        return clean
    return f"STI-{clean.replace(' ', '-')}"


def classify_storage_tier_item(score: float) -> str:
    """Names the band a storage tier item score falls in."""
    if score < 14.8:
        return "elevated"
    if score < 18.3:
        return "high"
    if score < 55.4:
        return "watch"
    if score < 97.4:
        return "critical"
    return "low"


def storage_tier_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27182.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27182.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_storage_tier_slots_for_item(items: list[StorageTierSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_storage_tier_items_from_slot(items: list[StorageTierSlot]) -> list[StorageTierItem]:
    out: list[StorageTierItem] = []
    for item in items:
        derived = new_storage_tier_item(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_storage_tier_item(item: StorageTierItem) -> float:
    return storage_tier_plan_weight(1, True)
