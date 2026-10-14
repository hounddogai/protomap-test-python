"""Global schedule entries: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.schedule.snapshot_exception import (
    SnapshotException,
    classify_snapshot_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalScheduleEntryStatus(StrEnum):
    """Where a global schedule entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalScheduleEntry:
    """A global schedule entry. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    summary: str
    pinned: bool
    unit: str
    starts_at: int
    priority: int
    model_id: str
    floor_value: float
    status: GlobalScheduleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalScheduleEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalScheduleEntryStatus) -> bool:
        match self.status:
            case GlobalScheduleEntryStatus.DRAFT:
                match next_:
                    case GlobalScheduleEntryStatus.ACTIVE | GlobalScheduleEntryStatus.SUSPENDED:
                        return True
                return False
            case GlobalScheduleEntryStatus.PENDING:
                match next_:
                    case GlobalScheduleEntryStatus.CLOSED:
                        return True
                return False
            case GlobalScheduleEntryStatus.ACTIVE:
                match next_:
                    case GlobalScheduleEntryStatus.CLOSED:
                        return True
                return False
            case GlobalScheduleEntryStatus.SUSPENDED:
                return next_ == GlobalScheduleEntryStatus.CLOSED
        return False

    def move_to(self, next_: GlobalScheduleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schedule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(self.drift + float(self.priority), 2)

    def copy(self) -> GlobalScheduleEntry:
        return GlobalScheduleEntry(
            code=self.code,
            label=self.label,
            drift=self.drift,
            summary=self.summary,
            pinned=self.pinned,
            unit=self.unit,
            starts_at=self.starts_at,
            priority=self.priority,
            model_id=self.model_id,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_schedule_entry(code: str, label: str) -> GlobalScheduleEntry:
    """Starts a global schedule entry in status draft."""
    return GlobalScheduleEntry(
        code=code,
        label=label,
        drift=0.0,
        summary="",
        pinned=False,
        unit="",
        starts_at=0,
        priority=0,
        model_id="",
        floor_value=0.0,
        status=GlobalScheduleEntryStatus.DRAFT,
    )


class GlobalScheduleEntryRule(Protocol):
    """A rule a global schedule entry must pass. Check returns its problems, or none."""

    def check(self, item: GlobalScheduleEntry) -> list[str]: ...


@dataclass
class GlobalScheduleEntryRequiredLabelRule:
    message: str

    def check(self, item: GlobalScheduleEntry) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalScheduleEntryAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: GlobalScheduleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is above maximum"]
        return []


@dataclass
class GlobalScheduleEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalScheduleEntry) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class GlobalScheduleEntryValidator:
    """Runs every rule of a global schedule entry."""

    rules: list[GlobalScheduleEntryRule]

    def validate(self, item: GlobalScheduleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalScheduleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalScheduleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schedule_entry_validator() -> GlobalScheduleEntryValidator:
    return GlobalScheduleEntryValidator(
        rules=[GlobalScheduleEntryRequiredLabelRule(message="global schedule entry needs this field"), GlobalScheduleEntryAllowedSummaryRule(allowed=["capped", "lenient"]), GlobalScheduleEntryStartsAtRangeRule(min=32, max=64)],
    )


class GlobalScheduleEntryStore(Protocol):
    """Keeps global schedule entries by code."""

    def find(self, code: str) -> GlobalScheduleEntry | None: ...

    def save(self, item: GlobalScheduleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalScheduleEntry]: ...


@dataclass
class MemoryGlobalScheduleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalScheduleEntry]
    order: list[str]

    def find(self, code: str) -> GlobalScheduleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalScheduleEntry) -> None:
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

    def list(self) -> list[GlobalScheduleEntry]:
        out: list[GlobalScheduleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schedule_entry_store() -> GlobalScheduleEntryStore:
    return MemoryGlobalScheduleEntryStore(items={}, order=[])


@dataclass
class CachedGlobalScheduleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalScheduleEntryStore
    entries: dict[str, GlobalScheduleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalScheduleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalScheduleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalScheduleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalScheduleEntry]:
        return self.inner.list()


def new_cached_global_schedule_entry_store(
    inner: MemoryGlobalScheduleEntryStore,
    ttl: int,
    clock: Clock,
) -> GlobalScheduleEntryStore:
    return CachedGlobalScheduleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalScheduleEntryQuery:
    """Selects global schedule entries. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalScheduleEntry) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalScheduleEntry]) -> list[GlobalScheduleEntry]:
        matched: list[GlobalScheduleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schedule_entries(
    store: GlobalScheduleEntryStore,
    query: GlobalScheduleEntryQuery,
) -> list[GlobalScheduleEntry]:
    return query.apply(store.list())


class GlobalScheduleEntryAdjuster(Protocol):
    """One step of the global schedule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalScheduleEntry, value: float) -> float: ...


@dataclass
class RoundingGlobalScheduleEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalScheduleEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalScheduleEntryFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: GlobalScheduleEntry, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapGlobalScheduleEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalScheduleEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalScheduleEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalScheduleEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalScheduleEntryEngine:
    """Runs the global schedule entry steps in order and keeps a trace of each."""

    steps: list[GlobalScheduleEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalScheduleEntry) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalScheduleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_schedule_entry_engine(flags: Registry) -> GlobalScheduleEntryEngine:
    return GlobalScheduleEntryEngine(
        steps=[RoundingGlobalScheduleEntryAdjuster(step=0.5), GlobalScheduleEntryFloorValueOffsetAdjuster(weight=1.6), CapGlobalScheduleEntryAdjuster(cap=46000.0), FlaggedGlobalScheduleEntryAdjuster(flags=flags, flag="global-schedule-entry-default", percent=6.5)],
        trace=[],
        floor=4.8,
        ceiling=45721.0,
    )


@dataclass
class GlobalScheduleEntryReport:
    """Totals of global schedule entries by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_global_schedule_entry_report(
    title: str,
    items: list[GlobalScheduleEntry],
    clock: Clock,
) -> GlobalScheduleEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalScheduleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalScheduleEntryWorkflow:
    """Moves global schedule entries through their life cycle and keeps a journal of what it did."""

    store: GlobalScheduleEntryStore
    validator: GlobalScheduleEntryValidator
    clock: Clock
    journal: list[str]
    engine: GlobalScheduleEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalScheduleEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalScheduleEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schedule entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_schedule_entry_workflow(
    store: GlobalScheduleEntryStore,
    clock: Clock,
    flags: Registry,
) -> GlobalScheduleEntryWorkflow:
    return GlobalScheduleEntryWorkflow(
        store=store,
        validator=default_global_schedule_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_global_schedule_entry_engine(flags),
    )


def classify_global_schedule_entry(score: float) -> str:
    """Names the band a global schedule entry score falls in."""
    if score < 24.1:
        return "ok"
    if score < 88.3:
        return "watch"
    return "low"


def global_schedule_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_snapshot_exceptions_for_entry(items: list[SnapshotException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_schedule_entries_from_exception(items: list[SnapshotException]) -> list[GlobalScheduleEntry]:
    out: list[GlobalScheduleEntry] = []
    for item in items:
        derived = new_global_schedule_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_global_schedule_entry(item: GlobalScheduleEntry) -> str:
    return classify_snapshot_exception(item.net_value())
