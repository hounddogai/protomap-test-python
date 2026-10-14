"""Incident adjustments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IncidentAdjustmentStatus(StrEnum):
    """Where a incident adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IncidentAdjustment:
    """A incident adjustment as the incident team keeps it."""

    code: str
    name: str
    unit: str
    phone: str
    title: str
    amount: float
    status: IncidentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentAdjustmentStatus) -> bool:
        match self.status:
            case IncidentAdjustmentStatus.REQUESTED:
                return next_ == IncidentAdjustmentStatus.REVOKED
            case IncidentAdjustmentStatus.GRANTED:
                return next_ == IncidentAdjustmentStatus.REVOKED or next_ == IncidentAdjustmentStatus.EXPIRED
            case IncidentAdjustmentStatus.REVOKED:
                match next_:
                    case IncidentAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> IncidentAdjustment:
        return IncidentAdjustment(
            code=self.code,
            name=self.name,
            unit=self.unit,
            phone=self.phone,
            title=self.title,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_incident_adjustment(code: str, name: str) -> IncidentAdjustment:
    """Starts a incident adjustment in status requested."""
    return IncidentAdjustment(
        code=code,
        name=name,
        unit="",
        phone="",
        title="",
        amount=0.0,
        status=IncidentAdjustmentStatus.REQUESTED,
    )


class IncidentAdjustmentStore(Protocol):
    """Keeps incident adjustments by code."""

    def find(self, code: str) -> IncidentAdjustment | None: ...

    def save(self, item: IncidentAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentAdjustment]: ...


@dataclass
class MemoryIncidentAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentAdjustment]
    order: list[str]

    def find(self, code: str) -> IncidentAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentAdjustment) -> None:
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

    def list(self) -> list[IncidentAdjustment]:
        out: list[IncidentAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_adjustment_store() -> IncidentAdjustmentStore:
    return MemoryIncidentAdjustmentStore(items={}, order=[])


@dataclass
class CachedIncidentAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentAdjustmentStore
    entries: dict[str, IncidentAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentAdjustment]:
        return self.inner.list()


def new_cached_incident_adjustment_store(
    inner: MemoryIncidentAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> IncidentAdjustmentStore:
    return CachedIncidentAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IncidentAdjustmentQuery:
    """Selects incident adjustments. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentAdjustment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentAdjustment]) -> list[IncidentAdjustment]:
        matched: list[IncidentAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_adjustments(
    store: IncidentAdjustmentStore,
    query: IncidentAdjustmentQuery,
) -> list[IncidentAdjustment]:
    return query.apply(store.list())


class IncidentAdjustmentStep(Protocol):
    """One step of the incident adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentAdjustment, value: float) -> float: ...


@dataclass
class RoundingIncidentAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapIncidentAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitIncidentAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: IncidentAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentIncidentAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentAdjustmentAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: IncidentAdjustment, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class IncidentAdjustmentEngine:
    """Runs the incident adjustment steps in order and keeps a trace of each."""

    steps: list[IncidentAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_adjustment_engine() -> IncidentAdjustmentEngine:
    return IncidentAdjustmentEngine(
        steps=[RoundingIncidentAdjustmentAdjuster(step=5.0), CapIncidentAdjustmentAdjuster(cap=47900.0), UnitIncidentAdjustmentAdjuster(factors={"retail": 1.3, "west": 0.98}), PercentIncidentAdjustmentAdjuster(percent=4.7), IncidentAdjustmentAmountOffsetAdjuster(weight=1.54)],
        trace=[],
        floor=3.4,
        ceiling=66518.5,
    )


@dataclass
class IncidentAdjustmentView:
    """How screens and exports show a incident adjustment."""

    code: str
    name: str
    unit: str
    phone: str
    title_text: str
    amount: str
    status_label: str


def to_incident_adjustment_view(item: IncidentAdjustment) -> IncidentAdjustmentView:
    return IncidentAdjustmentView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 120),
        unit=item.unit,
        phone=item.phone,
        title_text=item.title,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_adjustment_views(items: list[IncidentAdjustment]) -> list[IncidentAdjustmentView]:
    views: list[IncidentAdjustmentView] = []
    for item in items:
        views.append(to_incident_adjustment_view(item))
    return views


def sum_incident_adjustment_view(view: IncidentAdjustmentView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def normalize_incident_adjustment_code(code: str) -> str:
    """Puts a incident adjustment code in its canonical IA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IA-"):
        return clean
    return f"IA-{clean.replace(' ', '-')}"


def incident_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
