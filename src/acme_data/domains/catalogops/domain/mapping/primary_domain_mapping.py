"""Primary domain mappings: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryDomainMappingStatus(StrEnum):
    """Where a primary domain mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryDomainMapping:
    """A primary domain mapping as the domain team keeps it."""

    code: str
    label: str
    owner_team: str
    checksum: str
    reviewer: str
    archived: bool
    phone: str
    owner_id: str
    amount: float
    status: PrimaryDomainMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainMappingStatus) -> bool:
        match self.status:
            case PrimaryDomainMappingStatus.NEW:
                match next_:
                    case PrimaryDomainMappingStatus.RUNNING | PrimaryDomainMappingStatus.DONE:
                        return True
                return False
            case PrimaryDomainMappingStatus.QUEUED:
                return next_ == PrimaryDomainMappingStatus.DONE or next_ == PrimaryDomainMappingStatus.FAILED
            case PrimaryDomainMappingStatus.RUNNING:
                return next_ == PrimaryDomainMappingStatus.DONE
            case PrimaryDomainMappingStatus.DONE:
                match next_:
                    case PrimaryDomainMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDomainMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PrimaryDomainMapping:
        return PrimaryDomainMapping(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            checksum=self.checksum,
            reviewer=self.reviewer,
            archived=self.archived,
            phone=self.phone,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_domain_mapping(code: str, label: str) -> PrimaryDomainMapping:
    """Starts a primary domain mapping in status new."""
    return PrimaryDomainMapping(
        code=code,
        label=label,
        owner_team="",
        checksum="",
        reviewer="",
        archived=False,
        phone="",
        owner_id="",
        amount=0.0,
        status=PrimaryDomainMappingStatus.NEW,
    )


class PrimaryDomainMappingStore(Protocol):
    """Keeps primary domain mappings by code."""

    def find(self, code: str) -> PrimaryDomainMapping | None: ...

    def save(self, item: PrimaryDomainMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDomainMapping]: ...


@dataclass
class MemoryPrimaryDomainMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDomainMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryDomainMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDomainMapping) -> None:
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

    def list(self) -> list[PrimaryDomainMapping]:
        out: list[PrimaryDomainMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_domain_mapping_store() -> PrimaryDomainMappingStore:
    return MemoryPrimaryDomainMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryDomainMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDomainMappingStore
    entries: dict[str, PrimaryDomainMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDomainMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDomainMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDomainMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDomainMapping]:
        return self.inner.list()


def new_cached_primary_domain_mapping_store(
    inner: MemoryPrimaryDomainMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDomainMappingStore:
    return CachedPrimaryDomainMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDomainMappingQuery:
    """Selects primary domain mappings. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDomainMapping) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDomainMapping]) -> list[PrimaryDomainMapping]:
        matched: list[PrimaryDomainMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_domain_mappings(
    store: PrimaryDomainMappingStore,
    query: PrimaryDomainMappingQuery,
) -> list[PrimaryDomainMapping]:
    return query.apply(store.list())


class PrimaryDomainMappingStep(Protocol):
    """One step of the primary domain mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDomainMapping, value: float) -> float: ...


@dataclass
class PercentPrimaryDomainMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryDomainMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryDomainMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDomainMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryDomainMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDomainMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryDomainMappingEngine:
    """Runs the primary domain mapping steps in order and keeps a trace of each."""

    steps: list[PrimaryDomainMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryDomainMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryDomainMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_domain_mapping_engine() -> PrimaryDomainMappingEngine:
    return PrimaryDomainMappingEngine(
        steps=[PercentPrimaryDomainMappingAdjuster(percent=-21.4), TieredPrimaryDomainMappingAdjuster(bounds=[4024.0, 6325.0, 7234.0], rates=[0.92, 0.8, 0.96]), CapPrimaryDomainMappingAdjuster(cap=49668.0)],
        trace=[],
        floor=0.2,
        ceiling=14901.7,
    )


@dataclass
class PrimaryDomainMappingView:
    """How screens and exports show a primary domain mapping."""

    code: str
    label_text: str
    owner_team: str
    checksum: str
    reviewer: str
    archived_text: str
    phone_text: str
    owner_id: str
    amount: str
    status_label: str


def to_primary_domain_mapping_view(item: PrimaryDomainMapping) -> PrimaryDomainMappingView:
    return PrimaryDomainMappingView(
        code=item.code,
        label_text=truncate(item.label, 64),
        owner_team=item.owner_team,
        checksum=truncate(item.checksum, 64),
        reviewer=truncate(item.reviewer, 120),
        archived_text=f"{item.archived}",
        phone_text=item.phone,
        owner_id=item.owner_id,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_domain_mapping_views(items: list[PrimaryDomainMapping]) -> list[PrimaryDomainMappingView]:
    views: list[PrimaryDomainMappingView] = []
    for item in items:
        views.append(to_primary_domain_mapping_view(item))
    return views


def sum_primary_domain_mapping_view(view: PrimaryDomainMappingView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def primary_domain_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_primary_domain_mapping_code(code: str) -> str:
    """Puts a primary domain mapping code in its canonical PDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDM-"):
        return clean
    return f"PDM-{clean.replace(' ', '-')}"


def merge_primary_domain_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
