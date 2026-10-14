"""Tiered storage tier mappings: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredStorageTierMappingStatus(StrEnum):
    """Where a tiered storage tier mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredStorageTierMapping:
    """A tiered storage tier mapping as the storage tier team keeps it."""

    code: str
    label: str
    margin: float
    budget: float
    contact_email: str
    checksum: str
    notes: str
    sequence: int
    discount: float
    status: TieredStorageTierMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredStorageTierMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredStorageTierMappingStatus) -> bool:
        match self.status:
            case TieredStorageTierMappingStatus.REQUESTED:
                return next_ == TieredStorageTierMappingStatus.GRANTED
            case TieredStorageTierMappingStatus.GRANTED:
                return next_ == TieredStorageTierMappingStatus.REVOKED
            case TieredStorageTierMappingStatus.REVOKED:
                match next_:
                    case TieredStorageTierMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredStorageTierMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered storage tier mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered storage tier mapping'} {self.code}"

    def projected_value(self) -> float:
        return round(self.discount - self.margin, 2)

    def copy(self) -> TieredStorageTierMapping:
        return TieredStorageTierMapping(
            code=self.code,
            label=self.label,
            margin=self.margin,
            budget=self.budget,
            contact_email=self.contact_email,
            checksum=self.checksum,
            notes=self.notes,
            sequence=self.sequence,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_storage_tier_mapping(code: str, label: str) -> TieredStorageTierMapping:
    """Starts a tiered storage tier mapping in status requested."""
    return TieredStorageTierMapping(
        code=code,
        label=label,
        margin=0.0,
        budget=0.0,
        contact_email="",
        checksum="",
        notes="",
        sequence=0,
        discount=0.0,
        status=TieredStorageTierMappingStatus.REQUESTED,
    )


class TieredStorageTierMappingStore(Protocol):
    """Keeps tiered storage tier mappings by code."""

    def find(self, code: str) -> TieredStorageTierMapping | None: ...

    def save(self, item: TieredStorageTierMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredStorageTierMapping]: ...


@dataclass
class MemoryTieredStorageTierMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredStorageTierMapping]
    order: list[str]

    def find(self, code: str) -> TieredStorageTierMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredStorageTierMapping) -> None:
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

    def list(self) -> list[TieredStorageTierMapping]:
        out: list[TieredStorageTierMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_storage_tier_mapping_store() -> TieredStorageTierMappingStore:
    return MemoryTieredStorageTierMappingStore(items={}, order=[])


@dataclass
class CachedTieredStorageTierMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredStorageTierMappingStore
    entries: dict[str, TieredStorageTierMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredStorageTierMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredStorageTierMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredStorageTierMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredStorageTierMapping]:
        return self.inner.list()


def new_cached_tiered_storage_tier_mapping_store(
    inner: MemoryTieredStorageTierMappingStore,
    ttl: int,
    clock: Clock,
) -> TieredStorageTierMappingStore:
    return CachedTieredStorageTierMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredStorageTierMappingQuery:
    """Selects tiered storage tier mappings. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredStorageTierMapping) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredStorageTierMapping]) -> list[TieredStorageTierMapping]:
        matched: list[TieredStorageTierMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_storage_tier_mappings(
    store: TieredStorageTierMappingStore,
    query: TieredStorageTierMappingQuery,
) -> list[TieredStorageTierMapping]:
    return query.apply(store.list())


class TieredStorageTierMappingAdjuster(Protocol):
    """One step of the tiered storage tier mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float: ...


@dataclass
class LabelTieredStorageTierMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredStorageTierMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredStorageTierMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredStorageTierMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTieredStorageTierMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredStorageTierMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredStorageTierMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStorageTierMappingEngine:
    """Runs the tiered storage tier mapping steps in order and keeps a trace of each."""

    steps: list[TieredStorageTierMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredStorageTierMapping) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredStorageTierMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_storage_tier_mapping_engine(flags: Registry) -> TieredStorageTierMappingEngine:
    return TieredStorageTierMappingEngine(
        steps=[LabelTieredStorageTierMappingAdjuster(factors={"east": 1.29, "north": 0.95, "west": 1.11}), TieredTieredStorageTierMappingAdjuster(bounds=[3305.0, 7349.0], rates=[1.03, 1.0]), CapTieredStorageTierMappingAdjuster(cap=13417.0), FlaggedTieredStorageTierMappingAdjuster(flags=flags, flag="tiered-storage-tier-mapping-manual", percent=-3.3), PercentTieredStorageTierMappingAdjuster(percent=-16.5), RoundingTieredStorageTierMappingAdjuster(step=0.5)],
        trace=[],
        floor=1.5,
        ceiling=53099.3,
    )


@dataclass
class TieredStorageTierMappingView:
    """How screens and exports show a tiered storage tier mapping."""

    code: str
    label: str
    margin_text: str
    budget_text: str
    contact_email: str
    checksum: str
    notes: str
    sequence: str
    discount: str
    status_label: str


def to_tiered_storage_tier_mapping_view(item: TieredStorageTierMapping) -> TieredStorageTierMappingView:
    return TieredStorageTierMappingView(
        code=item.code,
        label=truncate(item.label, 120),
        margin_text=format(item.margin, ".2f"),
        budget_text=format(item.budget, ".2f"),
        contact_email=truncate(item.contact_email, 80),
        checksum=item.checksum,
        notes=item.notes,
        sequence=str(item.sequence),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_storage_tier_mapping_views(
    items: list[TieredStorageTierMapping],
) -> list[TieredStorageTierMappingView]:
    views: list[TieredStorageTierMappingView] = []
    for item in items:
        views.append(to_tiered_storage_tier_mapping_view(item))
    return views


def sum_tiered_storage_tier_mapping_view(view: TieredStorageTierMappingView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_budget = float(view.budget_text)
    parsed_sequence = int(view.sequence)
    return parsed_margin + parsed_budget + float(parsed_sequence)


def merge_tiered_storage_tier_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_storage_tier_mapping_code(code: str) -> str:
    """Puts a tiered storage tier mapping code in its canonical TSTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSTM-"):
        return clean
    return f"TSTM-{clean.replace(' ', '-')}"


def tiered_storage_tier_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
