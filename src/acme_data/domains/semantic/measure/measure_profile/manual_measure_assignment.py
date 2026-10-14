"""Manual measure assignments: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.claim.cache_entry_cycle import CacheEntryCycle
from acme_data.domains.semantic.cache_entry.claim.lenient_cache_entry_claim import (
    normalize_lenient_cache_entry_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualMeasureAssignmentStatus(StrEnum):
    """Where a manual measure assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualMeasureAssignment:
    """A manual measure assignment as the measure team keeps it."""

    code: str
    title: str
    quantity: int
    currency: str
    batch_size: int
    pinned: bool
    tags: list[str]
    timezone: str
    status: ManualMeasureAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMeasureAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualMeasureAssignmentStatus) -> bool:
        match self.status:
            case ManualMeasureAssignmentStatus.PROPOSED:
                return next_ == ManualMeasureAssignmentStatus.APPROVED or next_ == ManualMeasureAssignmentStatus.REJECTED
            case ManualMeasureAssignmentStatus.APPROVED:
                return next_ == ManualMeasureAssignmentStatus.REJECTED or next_ == ManualMeasureAssignmentStatus.WITHDRAWN
            case ManualMeasureAssignmentStatus.REJECTED:
                return next_ == ManualMeasureAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualMeasureAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual measure assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual measure assignment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(float(self.batch_size) * float(self.quantity), 2)

    def copy(self) -> ManualMeasureAssignment:
        return ManualMeasureAssignment(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            currency=self.currency,
            batch_size=self.batch_size,
            pinned=self.pinned,
            tags=self.tags,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_measure_assignment(code: str, title: str) -> ManualMeasureAssignment:
    """Starts a manual measure assignment in status proposed."""
    return ManualMeasureAssignment(
        code=code,
        title=title,
        quantity=0,
        currency="",
        batch_size=0,
        pinned=False,
        tags=[],
        timezone="",
        status=ManualMeasureAssignmentStatus.PROPOSED,
    )


class ManualMeasureAssignmentStore(Protocol):
    """Keeps manual measure assignments by code."""

    def find(self, code: str) -> ManualMeasureAssignment | None: ...

    def save(self, item: ManualMeasureAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualMeasureAssignment]: ...


@dataclass
class MemoryManualMeasureAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualMeasureAssignment]
    order: list[str]

    def find(self, code: str) -> ManualMeasureAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualMeasureAssignment) -> None:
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

    def list(self) -> list[ManualMeasureAssignment]:
        out: list[ManualMeasureAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_measure_assignment_store() -> ManualMeasureAssignmentStore:
    return MemoryManualMeasureAssignmentStore(items={}, order=[])


@dataclass
class CachedManualMeasureAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualMeasureAssignmentStore
    entries: dict[str, ManualMeasureAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualMeasureAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualMeasureAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualMeasureAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualMeasureAssignment]:
        return self.inner.list()


def new_cached_manual_measure_assignment_store(
    inner: MemoryManualMeasureAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ManualMeasureAssignmentStore:
    return CachedManualMeasureAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualMeasureAssignmentQuery:
    """Selects manual measure assignments. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualMeasureAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualMeasureAssignment]) -> list[ManualMeasureAssignment]:
        matched: list[ManualMeasureAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_measure_assignments(
    store: ManualMeasureAssignmentStore,
    query: ManualMeasureAssignmentQuery,
) -> list[ManualMeasureAssignment]:
    return query.apply(store.list())


class ManualMeasureAssignmentFactor(Protocol):
    """One step of the manual measure assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMeasureAssignment, value: float) -> float: ...


@dataclass
class ManualMeasureAssignmentQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ManualMeasureAssignment, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedManualMeasureAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualMeasureAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualMeasureAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualMeasureAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualMeasureAssignmentEngine:
    """Runs the manual measure assignment steps in order and keeps a trace of each."""

    steps: list[ManualMeasureAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualMeasureAssignment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualMeasureAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_measure_assignment_engine(flags: Registry) -> ManualMeasureAssignmentEngine:
    return ManualMeasureAssignmentEngine(
        steps=[ManualMeasureAssignmentQuantityOffsetAdjuster(weight=1.5), FlaggedManualMeasureAssignmentAdjuster(flags=flags, flag="manual-measure-assignment-manual", percent=-3.2), TieredManualMeasureAssignmentAdjuster(bounds=[1717.0, 3311.0, 4082.0, 7032.0], rates=[0.98, 0.85, 1.04, 1.01])],
        trace=[],
        floor=1.0,
        ceiling=92355.8,
    )


@dataclass
class ManualMeasureAssignmentView:
    """How screens and exports show a manual measure assignment."""

    code: str
    title_text: str
    quantity_text: str
    currency: str
    batch_size: str
    pinned_text: str
    timezone: str
    status_label: str


def to_manual_measure_assignment_view(item: ManualMeasureAssignment) -> ManualMeasureAssignmentView:
    return ManualMeasureAssignmentView(
        code=item.code,
        title_text=item.title,
        quantity_text=str(item.quantity),
        currency=item.currency,
        batch_size=str(item.batch_size),
        pinned_text=f"{item.pinned}",
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_measure_assignment_views(items: list[ManualMeasureAssignment]) -> list[ManualMeasureAssignmentView]:
    views: list[ManualMeasureAssignmentView] = []
    for item in items:
        views.append(to_manual_measure_assignment_view(item))
    return views


def sum_manual_measure_assignment_view(view: ManualMeasureAssignmentView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_quantity) + float(parsed_batch_size)


def normalize_manual_measure_assignment_code(code: str) -> str:
    """Puts a manual measure assignment code in its canonical MMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMA-"):
        return clean
    return f"MMA-{clean.replace(' ', '-')}"


def manual_measure_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_manual_measure_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-measure-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cache_entry_cycles_for_assignment(items: list[CacheEntryCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_manual_measure_assignments_from_cycle(items: list[CacheEntryCycle]) -> list[ManualMeasureAssignment]:
    out: list[ManualMeasureAssignment] = []
    for item in items:
        derived = new_manual_measure_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_manual_measure_assignment(item: ManualMeasureAssignment) -> str:
    return normalize_lenient_cache_entry_claim_code(item.code)
