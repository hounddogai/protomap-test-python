"""Snapshot ledgers: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class SnapshotLedgerStatus(StrEnum):
    """Where a snapshot ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotLedger:
    """A snapshot ledger. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    job_id: str
    ceiling: float
    cost: float
    summary: str
    status: SnapshotLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotLedgerStatus) -> bool:
        match self.status:
            case SnapshotLedgerStatus.DRAFT:
                match next_:
                    case SnapshotLedgerStatus.PENDING:
                        return True
                return False
            case SnapshotLedgerStatus.PENDING:
                return next_ == SnapshotLedgerStatus.SUSPENDED
            case SnapshotLedgerStatus.ACTIVE:
                match next_:
                    case SnapshotLedgerStatus.SUSPENDED:
                        return True
                return False
            case SnapshotLedgerStatus.SUSPENDED:
                return next_ == SnapshotLedgerStatus.CLOSED
        return False

    def move_to(self, next_: SnapshotLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.watermark) * self.cost, 2)

    def copy(self) -> SnapshotLedger:
        return SnapshotLedger(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            job_id=self.job_id,
            ceiling=self.ceiling,
            cost=self.cost,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_ledger(code: str, title: str) -> SnapshotLedger:
    """Starts a snapshot ledger in status draft."""
    return SnapshotLedger(
        code=code,
        title=title,
        watermark=0,
        job_id="",
        ceiling=0.0,
        cost=0.0,
        summary="",
        status=SnapshotLedgerStatus.DRAFT,
    )


class SnapshotLedgerRule(Protocol):
    """A rule a snapshot ledger must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotLedger) -> list[str]: ...


@dataclass
class SnapshotLedgerJobIdLengthRule:
    max_length: int

    def check(self, item: SnapshotLedger) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotLedgerRequiredJobIdRule:
    message: str

    def check(self, item: SnapshotLedger) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotLedgerRequiredCodeRule:
    message: str

    def check(self, item: SnapshotLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotLedgerCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotLedger) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotLedgerCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotLedgerValidator:
    """Runs every rule of a snapshot ledger."""

    rules: list[SnapshotLedgerRule]

    def validate(self, item: SnapshotLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_ledger_validator() -> SnapshotLedgerValidator:
    return SnapshotLedgerValidator(
        rules=[SnapshotLedgerJobIdLengthRule(max_length=255), SnapshotLedgerRequiredJobIdRule(message="snapshot ledger needs this field"), SnapshotLedgerRequiredCodeRule(message="snapshot ledger needs this field"), SnapshotLedgerCeilingRangeRule(min=2.5, max=602.4), SnapshotLedgerCodeLengthRule(max_length=64)],
    )


class SnapshotLedgerStore(Protocol):
    """Keeps snapshot ledgers by code."""

    def find(self, code: str) -> SnapshotLedger | None: ...

    def save(self, item: SnapshotLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotLedger]: ...


@dataclass
class MemorySnapshotLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotLedger]
    order: list[str]

    def find(self, code: str) -> SnapshotLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotLedger) -> None:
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

    def list(self) -> list[SnapshotLedger]:
        out: list[SnapshotLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_ledger_store() -> SnapshotLedgerStore:
    return MemorySnapshotLedgerStore(items={}, order=[])


@dataclass
class CachedSnapshotLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotLedgerStore
    entries: dict[str, SnapshotLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotLedger]:
        return self.inner.list()


def new_cached_snapshot_ledger_store(
    inner: MemorySnapshotLedgerStore,
    ttl: int,
    clock: Clock,
) -> SnapshotLedgerStore:
    return CachedSnapshotLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotLedgerQuery:
    """Selects snapshot ledgers. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotLedger]) -> list[SnapshotLedger]:
        matched: list[SnapshotLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_ledgers(store: SnapshotLedgerStore, query: SnapshotLedgerQuery) -> list[SnapshotLedger]:
    return query.apply(store.list())


class SnapshotLedgerModifier(Protocol):
    """One step of the snapshot ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotLedger, value: float) -> float: ...


@dataclass
class TitleSnapshotLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SnapshotLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSnapshotLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSnapshotLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSnapshotLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotLedgerEngine:
    """Runs the snapshot ledger steps in order and keeps a trace of each."""

    steps: list[SnapshotLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotLedger) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_ledger_engine() -> SnapshotLedgerEngine:
    return SnapshotLedgerEngine(
        steps=[TitleSnapshotLedgerAdjuster(factors={"central": 0.75}), PercentSnapshotLedgerAdjuster(percent=-11.8), CapSnapshotLedgerAdjuster(cap=32344.0), MinimumSnapshotLedgerAdjuster(minimum=3.9)],
        trace=[],
        floor=4.2,
        ceiling=52937.6,
    )


@dataclass
class SnapshotLedgerWorkflow:
    """Moves snapshot ledgers through their life cycle and keeps a journal of what it did."""

    store: SnapshotLedgerStore
    validator: SnapshotLedgerValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotLedgerStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotLedgerStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_snapshot_ledger_workflow(store: SnapshotLedgerStore, clock: Clock) -> SnapshotLedgerWorkflow:
    return SnapshotLedgerWorkflow(
        store=store,
        validator=default_snapshot_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_ledger_engine(),
    )


def normalize_snapshot_ledger_code(code: str) -> str:
    """Puts a snapshot ledger code in its canonical SL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SL-"):
        return clean
    return f"SL-{clean.replace(' ', '-')}"


def merge_snapshot_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
