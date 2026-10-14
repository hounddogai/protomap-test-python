"""Cell run slots: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunSlotStatus(StrEnum):
    """Where a cell run slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunSlot:
    """One cell run slot, with what the planners need to act on it."""

    code: str
    name: str
    floor_value: float
    grace_days: int
    amount: float
    rate: float
    status: CellRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunSlotStatus) -> bool:
        match self.status:
            case CellRunSlotStatus.OPEN:
                match next_:
                    case CellRunSlotStatus.REOPENED:
                        return True
                return False
            case CellRunSlotStatus.IN_REVIEW:
                return next_ == CellRunSlotStatus.ARCHIVED
            case CellRunSlotStatus.RESOLVED:
                return next_ == CellRunSlotStatus.REOPENED or next_ == CellRunSlotStatus.ARCHIVED
            case CellRunSlotStatus.REOPENED:
                match next_:
                    case CellRunSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cell run slot'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.grace_days) + self.floor_value, 2)

    def copy(self) -> CellRunSlot:
        return CellRunSlot(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            amount=self.amount,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_slot(code: str, name: str) -> CellRunSlot:
    """Starts a cell run slot in status open."""
    return CellRunSlot(
        code=code,
        name=name,
        floor_value=0.0,
        grace_days=0,
        amount=0.0,
        rate=0.0,
        status=CellRunSlotStatus.OPEN,
    )


class CellRunSlotStore(Protocol):
    """Keeps cell run slots by code."""

    def find(self, code: str) -> CellRunSlot | None: ...

    def save(self, item: CellRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunSlot]: ...


@dataclass
class MemoryCellRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunSlot]
    order: list[str]

    def find(self, code: str) -> CellRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunSlot) -> None:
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

    def list(self) -> list[CellRunSlot]:
        out: list[CellRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_slot_store() -> CellRunSlotStore:
    return MemoryCellRunSlotStore(items={}, order=[])


@dataclass
class CachedCellRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunSlotStore
    entries: dict[str, CellRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunSlot]:
        return self.inner.list()


def new_cached_cell_run_slot_store(inner: MemoryCellRunSlotStore, ttl: int, clock: Clock) -> CellRunSlotStore:
    return CachedCellRunSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunSlotQuery:
    """Selects cell run slots. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunSlot]) -> list[CellRunSlot]:
        matched: list[CellRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_slots(store: CellRunSlotStore, query: CellRunSlotQuery) -> list[CellRunSlot]:
    return query.apply(store.list())


class CellRunSlotFactor(Protocol):
    """One step of the cell run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunSlot, value: float) -> float: ...


@dataclass
class PercentCellRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunSlotRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: CellRunSlot, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class NameCellRunSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CellRunSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunSlotEngine:
    """Runs the cell run slot steps in order and keeps a trace of each."""

    steps: list[CellRunSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunSlot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[CellRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_slot_engine() -> CellRunSlotEngine:
    return CellRunSlotEngine(
        steps=[PercentCellRunSlotAdjuster(percent=-16.4), CellRunSlotRateOffsetAdjuster(weight=0.13), NameCellRunSlotAdjuster(factors={"east": 1.29, "west": 0.73})],
        trace=[],
        floor=3.7,
        ceiling=22592.8,
    )


@dataclass
class CellRunSlotView:
    """How screens and exports show a cell run slot."""

    code_text: str
    name: str
    floor_value: str
    grace_days_text: str
    amount_text: str
    rate_text: str
    status_label: str


def to_cell_run_slot_view(item: CellRunSlot) -> CellRunSlotView:
    return CellRunSlotView(
        code_text=truncate(item.code, 64),
        name=truncate(item.name, 64),
        floor_value=format(item.floor_value, ".2f"),
        grace_days_text=str(item.grace_days),
        amount_text=format(item.amount, ".2f"),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_slot_views(items: list[CellRunSlot]) -> list[CellRunSlotView]:
    views: list[CellRunSlotView] = []
    for item in items:
        views.append(to_cell_run_slot_view(item))
    return views


def sum_cell_run_slot_view(view: CellRunSlotView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_grace_days = int(view.grace_days_text)
    parsed_amount = float(view.amount_text)
    return parsed_floor_value + float(parsed_grace_days) + parsed_amount


@dataclass
class CellRunSlotReport:
    """Totals of cell run slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_cell_run_slot_report(title: str, items: list[CellRunSlot], clock: Clock) -> CellRunSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return CellRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_cell_run_slot(score: float) -> str:
    """Names the band a cell run slot score falls in."""
    if score < 47.3:
        return "low"
    if score < 56.0:
        return "elevated"
    if score < 95.2:
        return "minimal"
    return "ok"


def merge_cell_run_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cell_run_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
