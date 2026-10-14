"""Cell run mappings: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CellRunMappingStatus(StrEnum):
    """Where a cell run mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CellRunMapping:
    """The record of a cell run mapping and its current status."""

    code: str
    name: str
    updated_at: int
    retries: int
    external_ref: str
    attempts: int
    model_id: str
    status: CellRunMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CellRunMappingStatus) -> bool:
        match self.status:
            case CellRunMappingStatus.IDLE:
                return next_ == CellRunMappingStatus.WARMING or next_ == CellRunMappingStatus.STOPPED
            case CellRunMappingStatus.WARMING:
                return next_ == CellRunMappingStatus.STOPPED
            case CellRunMappingStatus.READY:
                return next_ == CellRunMappingStatus.DRAINING or next_ == CellRunMappingStatus.STOPPED
            case CellRunMappingStatus.DRAINING:
                return next_ == CellRunMappingStatus.STOPPED
        return False

    def move_to(self, next_: CellRunMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.retries) * float(self.updated_at), 2)

    def copy(self) -> CellRunMapping:
        return CellRunMapping(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            retries=self.retries,
            external_ref=self.external_ref,
            attempts=self.attempts,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_mapping(code: str, name: str) -> CellRunMapping:
    """Starts a cell run mapping in status idle."""
    return CellRunMapping(
        code=code,
        name=name,
        updated_at=0,
        retries=0,
        external_ref="",
        attempts=0,
        model_id="",
        status=CellRunMappingStatus.IDLE,
    )


class CellRunMappingStore(Protocol):
    """Keeps cell run mappings by code."""

    def find(self, code: str) -> CellRunMapping | None: ...

    def save(self, item: CellRunMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunMapping]: ...


@dataclass
class MemoryCellRunMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunMapping]
    order: list[str]

    def find(self, code: str) -> CellRunMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunMapping) -> None:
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

    def list(self) -> list[CellRunMapping]:
        out: list[CellRunMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_mapping_store() -> CellRunMappingStore:
    return MemoryCellRunMappingStore(items={}, order=[])


@dataclass
class CachedCellRunMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunMappingStore
    entries: dict[str, CellRunMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunMapping]:
        return self.inner.list()


def new_cached_cell_run_mapping_store(
    inner: MemoryCellRunMappingStore,
    ttl: int,
    clock: Clock,
) -> CellRunMappingStore:
    return CachedCellRunMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunMappingQuery:
    """Selects cell run mappings. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunMapping]) -> list[CellRunMapping]:
        matched: list[CellRunMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_mappings(store: CellRunMappingStore, query: CellRunMappingQuery) -> list[CellRunMapping]:
    return query.apply(store.list())


class CellRunMappingFactor(Protocol):
    """One step of the cell run mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunMapping, value: float) -> float: ...


@dataclass
class CapCellRunMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCellRunMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunMappingUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class PercentCellRunMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameCellRunMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCellRunMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunMappingEngine:
    """Runs the cell run mapping steps in order and keeps a trace of each."""

    steps: list[CellRunMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CellRunMapping) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cell_run_mapping_engine(flags: Registry) -> CellRunMappingEngine:
    return CellRunMappingEngine(
        steps=[CapCellRunMappingAdjuster(cap=33295.0), RoundingCellRunMappingAdjuster(step=0.25), CellRunMappingUpdatedAtOffsetAdjuster(weight=0.66), PercentCellRunMappingAdjuster(percent=-11.9), NameCellRunMappingAdjuster(factors={"central": 0.89, "online": 0.82, "east": 1.24}), FlaggedCellRunMappingAdjuster(flags=flags, flag="cell-run-mapping-fallback", percent=2.0)],
        trace=[],
        floor=4.2,
        ceiling=52545.3,
    )


@dataclass
class CellRunMappingView:
    """How screens and exports show a cell run mapping."""

    code: str
    name: str
    updated_at_text: str
    retries: str
    external_ref: str
    attempts: str
    model_id_text: str
    status_label: str


def to_cell_run_mapping_view(item: CellRunMapping) -> CellRunMappingView:
    return CellRunMappingView(
        code=item.code,
        name=truncate(item.name, 120),
        updated_at_text=str(item.updated_at),
        retries=str(item.retries),
        external_ref=item.external_ref,
        attempts=str(item.attempts),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_mapping_views(items: list[CellRunMapping]) -> list[CellRunMappingView]:
    views: list[CellRunMappingView] = []
    for item in items:
        views.append(to_cell_run_mapping_view(item))
    return views


def sum_cell_run_mapping_view(view: CellRunMappingView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_retries = int(view.retries)
    parsed_attempts = int(view.attempts)
    return float(parsed_updated_at) + float(parsed_retries) + float(parsed_attempts)


@dataclass
class CellRunMappingReport:
    """Totals of cell run mappings by name."""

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


def build_cell_run_mapping_report(title: str, items: list[CellRunMapping], clock: Clock) -> CellRunMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return CellRunMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60796.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60796.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_cell_run_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_cell_run_mapping_code(code: str) -> str:
    """Puts a cell run mapping code in its canonical CRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRM-"):
        return clean
    return f"CRM-{clean.replace(' ', '-')}"
