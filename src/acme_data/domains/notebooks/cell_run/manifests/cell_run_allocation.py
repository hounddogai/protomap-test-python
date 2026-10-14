"""Cell run allocations: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CellRunAllocationStatus(StrEnum):
    """Where a cell run allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CellRunAllocation:
    """A cell run allocation. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    created_at: int
    pinned: bool
    tags: list[str]
    accuracy: float
    label: str
    external_ref: str
    ends_at: int
    status: CellRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CellRunAllocationStatus) -> bool:
        match self.status:
            case CellRunAllocationStatus.IDLE:
                match next_:
                    case CellRunAllocationStatus.WARMING | CellRunAllocationStatus.STOPPED:
                        return True
                return False
            case CellRunAllocationStatus.WARMING:
                return next_ == CellRunAllocationStatus.DRAINING
            case CellRunAllocationStatus.READY:
                match next_:
                    case CellRunAllocationStatus.STOPPED:
                        return True
                return False
            case CellRunAllocationStatus.DRAINING:
                return next_ == CellRunAllocationStatus.STOPPED
        return False

    def move_to(self, next_: CellRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.created_at) * self.accuracy, 2)

    def copy(self) -> CellRunAllocation:
        return CellRunAllocation(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            created_at=self.created_at,
            pinned=self.pinned,
            tags=self.tags,
            accuracy=self.accuracy,
            label=self.label,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_allocation(code: str, name: str) -> CellRunAllocation:
    """Starts a cell run allocation in status idle."""
    return CellRunAllocation(
        code=code,
        name=name,
        ratio=0.0,
        created_at=0,
        pinned=False,
        tags=[],
        accuracy=0.0,
        label="",
        external_ref="",
        ends_at=0,
        status=CellRunAllocationStatus.IDLE,
    )


class CellRunAllocationRule(Protocol):
    """A rule a cell run allocation must pass. Check returns its problems, or none."""

    def check(self, item: CellRunAllocation) -> list[str]: ...


@dataclass
class CellRunAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunAllocation) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunAllocationNameLengthRule:
    max_length: int

    def check(self, item: CellRunAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAllocationCodeLengthRule:
    max_length: int

    def check(self, item: CellRunAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAllocationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CellRunAllocation) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class CellRunAllocationValidator:
    """Runs every rule of a cell run allocation."""

    rules: list[CellRunAllocationRule]

    def validate(self, item: CellRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_allocation_validator() -> CellRunAllocationValidator:
    return CellRunAllocationValidator(
        rules=[CellRunAllocationEndsAtRangeRule(min=80, max=80), CellRunAllocationNameLengthRule(max_length=120), CellRunAllocationCodeLengthRule(max_length=3600), CellRunAllocationAccuracyRangeRule(min=7.8, max=1281.6)],
    )


class CellRunAllocationStore(Protocol):
    """Keeps cell run allocations by code."""

    def find(self, code: str) -> CellRunAllocation | None: ...

    def save(self, item: CellRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunAllocation]: ...


@dataclass
class MemoryCellRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunAllocation]
    order: list[str]

    def find(self, code: str) -> CellRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunAllocation) -> None:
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

    def list(self) -> list[CellRunAllocation]:
        out: list[CellRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_allocation_store() -> CellRunAllocationStore:
    return MemoryCellRunAllocationStore(items={}, order=[])


@dataclass
class CachedCellRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunAllocationStore
    entries: dict[str, CellRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunAllocation]:
        return self.inner.list()


def new_cached_cell_run_allocation_store(
    inner: MemoryCellRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> CellRunAllocationStore:
    return CachedCellRunAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunAllocationQuery:
    """Selects cell run allocations. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunAllocation]) -> list[CellRunAllocation]:
        matched: list[CellRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_allocations(
    store: CellRunAllocationStore,
    query: CellRunAllocationQuery,
) -> list[CellRunAllocation]:
    return query.apply(store.list())


class CellRunAllocationModifier(Protocol):
    """One step of the cell run allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunAllocation, value: float) -> float: ...


@dataclass
class CapCellRunAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameCellRunAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CellRunAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCellRunAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCellRunAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCellRunAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CellRunAllocationEngine:
    """Runs the cell run allocation steps in order and keeps a trace of each."""

    steps: list[CellRunAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CellRunAllocation) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cell_run_allocation_engine() -> CellRunAllocationEngine:
    return CellRunAllocationEngine(
        steps=[CapCellRunAllocationAdjuster(cap=795.0), NameCellRunAllocationAdjuster(factors={"online": 0.82, "retail": 1.25}), TieredCellRunAllocationAdjuster(bounds=[793.0, 2442.0, 3888.0, 9391.0], rates=[0.82, 1.11, 0.99, 1.04]), RoundingCellRunAllocationAdjuster(step=1.0), PercentCellRunAllocationAdjuster(percent=-8.1)],
        trace=[],
        floor=2.0,
        ceiling=71613.8,
    )


@dataclass
class CellRunAllocationView:
    """How screens and exports show a cell run allocation."""

    code: str
    name: str
    ratio: str
    created_at_text: str
    pinned: str
    accuracy: str
    label: str
    external_ref: str
    ends_at: str
    status_label: str


def to_cell_run_allocation_view(item: CellRunAllocation) -> CellRunAllocationView:
    return CellRunAllocationView(
        code=item.code,
        name=item.name,
        ratio=format(item.ratio, ".2f"),
        created_at_text=str(item.created_at),
        pinned=f"{item.pinned}",
        accuracy=format(item.accuracy, ".2f"),
        label=item.label,
        external_ref=truncate(item.external_ref, 120),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_allocation_views(items: list[CellRunAllocation]) -> list[CellRunAllocationView]:
    views: list[CellRunAllocationView] = []
    for item in items:
        views.append(to_cell_run_allocation_view(item))
    return views


def sum_cell_run_allocation_view(view: CellRunAllocationView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_created_at = int(view.created_at_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_ratio + float(parsed_created_at) + parsed_accuracy


@dataclass
class CellRunAllocationManager:
    """Moves cell run allocations through their life cycle and keeps a journal of what it did."""

    store: CellRunAllocationStore
    validator: CellRunAllocationValidator
    clock: Clock
    journal: list[str]
    engine: CellRunAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run allocation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_allocation_manager(store: CellRunAllocationStore, clock: Clock) -> CellRunAllocationManager:
    return CellRunAllocationManager(
        store=store,
        validator=default_cell_run_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_allocation_engine(),
    )


def cell_run_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50144.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cell_run_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_cell_run_allocation_code(code: str) -> str:
    """Puts a cell run allocation code in its canonical CRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRA-"):
        return clean
    return f"CRA-{clean.replace(' ', '-')}"
