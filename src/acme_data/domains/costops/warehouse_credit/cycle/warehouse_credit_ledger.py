"""Warehouse credit ledgers: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditLedgerStatus(StrEnum):
    """Where a warehouse credit ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditLedger:
    """One warehouse credit ledger, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    floor_value: float
    category: str
    bytes_scanned: int
    duration_minutes: int
    status: WarehouseCreditLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditLedgerStatus) -> bool:
        match self.status:
            case WarehouseCreditLedgerStatus.PROPOSED:
                match next_:
                    case WarehouseCreditLedgerStatus.WITHDRAWN:
                        return True
                return False
            case WarehouseCreditLedgerStatus.APPROVED:
                return next_ == WarehouseCreditLedgerStatus.REJECTED or next_ == WarehouseCreditLedgerStatus.WITHDRAWN
            case WarehouseCreditLedgerStatus.REJECTED:
                return next_ == WarehouseCreditLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: WarehouseCreditLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.floor_value * float(self.bytes_scanned), 2)

    def copy(self) -> WarehouseCreditLedger:
        return WarehouseCreditLedger(
            code=self.code,
            label=self.label,
            version=self.version,
            floor_value=self.floor_value,
            category=self.category,
            bytes_scanned=self.bytes_scanned,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_warehouse_credit_ledger(code: str, label: str) -> WarehouseCreditLedger:
    """Starts a warehouse credit ledger in status proposed."""
    return WarehouseCreditLedger(
        code=code,
        label=label,
        version=0,
        floor_value=0.0,
        category="",
        bytes_scanned=0,
        duration_minutes=0,
        status=WarehouseCreditLedgerStatus.PROPOSED,
    )


class WarehouseCreditLedgerStore(Protocol):
    """Keeps warehouse credit ledgers by code."""

    def find(self, code: str) -> WarehouseCreditLedger | None: ...

    def save(self, item: WarehouseCreditLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditLedger]: ...


@dataclass
class MemoryWarehouseCreditLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditLedger]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditLedger) -> None:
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

    def list(self) -> list[WarehouseCreditLedger]:
        out: list[WarehouseCreditLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_ledger_store() -> WarehouseCreditLedgerStore:
    return MemoryWarehouseCreditLedgerStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditLedgerStore
    entries: dict[str, WarehouseCreditLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditLedger]:
        return self.inner.list()


def new_cached_warehouse_credit_ledger_store(
    inner: MemoryWarehouseCreditLedgerStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditLedgerStore:
    return CachedWarehouseCreditLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditLedgerQuery:
    """Selects warehouse credit ledgers. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditLedger]) -> list[WarehouseCreditLedger]:
        matched: list[WarehouseCreditLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_ledgers(
    store: WarehouseCreditLedgerStore,
    query: WarehouseCreditLedgerQuery,
) -> list[WarehouseCreditLedger]:
    return query.apply(store.list())


class WarehouseCreditLedgerStep(Protocol):
    """One step of the warehouse credit ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float: ...


@dataclass
class WarehouseCreditLedgerBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentWarehouseCreditLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWarehouseCreditLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWarehouseCreditLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryWarehouseCreditLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWarehouseCreditLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditLedgerEngine:
    """Runs the warehouse credit ledger steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditLedger) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_ledger_engine() -> WarehouseCreditLedgerEngine:
    return WarehouseCreditLedgerEngine(
        steps=[WarehouseCreditLedgerBytesScannedOffsetAdjuster(weight=1.94), PercentWarehouseCreditLedgerAdjuster(percent=12.0), CapWarehouseCreditLedgerAdjuster(cap=16412.0), RoundingWarehouseCreditLedgerAdjuster(step=0.25), CategoryWarehouseCreditLedgerAdjuster(factors={"south": 1.36, "online": 0.96, "central": 1.09}), MinimumWarehouseCreditLedgerAdjuster(minimum=40.9)],
        trace=[],
        floor=0.2,
        ceiling=52149.9,
    )


@dataclass
class WarehouseCreditLedgerReport:
    """Totals of warehouse credit ledgers by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_warehouse_credit_ledger_report(
    title: str,
    items: list[WarehouseCreditLedger],
    clock: Clock,
) -> WarehouseCreditLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_warehouse_credit_ledger(score: float) -> str:
    """Names the band a warehouse credit ledger score falls in."""
    if score < 26.8:
        return "high"
    if score < 43.9:
        return "watch"
    return "minimal"


def warehouse_credit_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def warehouse_credit_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87279.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87279.0:
            break
        spent += amount
        accepted += 1
    return accepted
