"""Cursor records: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.regional_run_rollup.legacy_sync_run_allocation import (
    legacy_sync_run_allocation_weight,
)
from acme_data.domains.ingestion.sync_run.regional_run_rollup.strict_sync_run_policy import StrictSyncRunPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorRecordStatus(StrEnum):
    """Where a cursor record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CursorRecord:
    """A cursor record as the cursor team keeps it."""

    code: str
    name: str
    partition: str
    active: bool
    updated_at: int
    batch_size: int
    version: int
    discount: float
    column: str
    dataset_id: str
    status: CursorRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CursorRecordStatus) -> bool:
        match self.status:
            case CursorRecordStatus.IDLE:
                return next_ == CursorRecordStatus.READY or next_ == CursorRecordStatus.DRAINING
            case CursorRecordStatus.WARMING:
                match next_:
                    case CursorRecordStatus.STOPPED:
                        return True
                return False
            case CursorRecordStatus.READY:
                return next_ == CursorRecordStatus.STOPPED
            case CursorRecordStatus.DRAINING:
                return next_ == CursorRecordStatus.STOPPED
        return False

    def move_to(self, next_: CursorRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(self.discount * float(self.batch_size), 2)

    def copy(self) -> CursorRecord:
        return CursorRecord(
            code=self.code,
            name=self.name,
            partition=self.partition,
            active=self.active,
            updated_at=self.updated_at,
            batch_size=self.batch_size,
            version=self.version,
            discount=self.discount,
            column=self.column,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_record(code: str, name: str) -> CursorRecord:
    """Starts a cursor record in status idle."""
    return CursorRecord(
        code=code,
        name=name,
        partition="",
        active=False,
        updated_at=0,
        batch_size=0,
        version=0,
        discount=0.0,
        column="",
        dataset_id="",
        status=CursorRecordStatus.IDLE,
    )


class CursorRecordRule(Protocol):
    """A rule a cursor record must pass. Check returns its problems, or none."""

    def check(self, item: CursorRecord) -> list[str]: ...


@dataclass
class CursorRecordRequiredPartitionRule:
    message: str

    def check(self, item: CursorRecord) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorRecordUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorRecord) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class CursorRecordDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CursorRecord) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorRecordCodePrefixRule:
    prefix: str

    def check(self, item: CursorRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorRecordValidator:
    """Runs every rule of a cursor record."""

    rules: list[CursorRecordRule]

    def validate(self, item: CursorRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_record_validator() -> CursorRecordValidator:
    return CursorRecordValidator(
        rules=[CursorRecordRequiredPartitionRule(message="cursor record needs this field"), CursorRecordUpdatedAtRangeRule(min=80, max=86400), CursorRecordDiscountRangeRule(min=7.3, max=3213.8), CursorRecordCodePrefixRule(prefix="X")],
    )


class CursorRecordStore(Protocol):
    """Keeps cursor records by code."""

    def find(self, code: str) -> CursorRecord | None: ...

    def save(self, item: CursorRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorRecord]: ...


@dataclass
class MemoryCursorRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorRecord]
    order: list[str]

    def find(self, code: str) -> CursorRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorRecord) -> None:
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

    def list(self) -> list[CursorRecord]:
        out: list[CursorRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_record_store() -> CursorRecordStore:
    return MemoryCursorRecordStore(items={}, order=[])


@dataclass
class CachedCursorRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorRecordStore
    entries: dict[str, CursorRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorRecord]:
        return self.inner.list()


def new_cached_cursor_record_store(inner: MemoryCursorRecordStore, ttl: int, clock: Clock) -> CursorRecordStore:
    return CachedCursorRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorRecordQuery:
    """Selects cursor records. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorRecord]) -> list[CursorRecord]:
        matched: list[CursorRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_records(store: CursorRecordStore, query: CursorRecordQuery) -> list[CursorRecord]:
    return query.apply(store.list())


class CursorRecordStep(Protocol):
    """One step of the cursor record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorRecord, value: float) -> float: ...


@dataclass
class MinimumCursorRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCursorRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCursorRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameCursorRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CursorRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorRecordEngine:
    """Runs the cursor record steps in order and keeps a trace of each."""

    steps: list[CursorRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorRecord) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[CursorRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_record_engine(flags: Registry) -> CursorRecordEngine:
    return CursorRecordEngine(
        steps=[MinimumCursorRecordAdjuster(minimum=32.9), FlaggedCursorRecordAdjuster(flags=flags, flag="cursor-record-primary", percent=-5.9), CapCursorRecordAdjuster(cap=46665.0), RoundingCursorRecordAdjuster(step=5.0), NameCursorRecordAdjuster(factors={"east": 1.24, "south": 0.96})],
        trace=[],
        floor=4.1,
        ceiling=53553.8,
    )


@dataclass
class CursorRecordView:
    """How screens and exports show a cursor record."""

    code_text: str
    name: str
    partition: str
    active_text: str
    updated_at_text: str
    batch_size_text: str
    version: str
    discount: str
    column: str
    dataset_id: str
    status_label: str


def to_cursor_record_view(item: CursorRecord) -> CursorRecordView:
    return CursorRecordView(
        code_text=item.code,
        name=item.name,
        partition=truncate(item.partition, 80),
        active_text=f"{item.active}",
        updated_at_text=str(item.updated_at),
        batch_size_text=str(item.batch_size),
        version=str(item.version),
        discount=format(item.discount, ".2f"),
        column=item.column,
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_record_views(items: list[CursorRecord]) -> list[CursorRecordView]:
    views: list[CursorRecordView] = []
    for item in items:
        views.append(to_cursor_record_view(item))
    return views


def sum_cursor_record_view(view: CursorRecordView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_version = int(view.version)
    return float(parsed_updated_at) + float(parsed_batch_size) + float(parsed_version)


@dataclass
class CursorRecordReport:
    """Totals of cursor records by name."""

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


def build_cursor_record_report(title: str, items: list[CursorRecord], clock: Clock) -> CursorRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return CursorRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorRecordManager:
    """Moves cursor records through their life cycle and keeps a journal of what it did."""

    store: CursorRecordStore
    validator: CursorRecordValidator
    clock: Clock
    journal: list[str]
    engine: CursorRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor record {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cursor_record_manager(store: CursorRecordStore, clock: Clock, flags: Registry) -> CursorRecordManager:
    return CursorRecordManager(
        store=store,
        validator=default_cursor_record_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_record_engine(flags),
    )


def cursor_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def cursor_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_record_code(code: str) -> str:
    """Puts a cursor record code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def cursor_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20307.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20307.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_sync_run_policies_for_record(items: list[StrictSyncRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_cursor_records_from_policy(items: list[StrictSyncRunPolicy]) -> list[CursorRecord]:
    out: list[CursorRecord] = []
    for item in items:
        derived = new_cursor_record(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_cursor_record(item: CursorRecord) -> float:
    return legacy_sync_run_allocation_weight(9, True)
