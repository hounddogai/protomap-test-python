"""Pending dead letter ledgers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDeadLetterLedgerStatus(StrEnum):
    """Where a pending dead letter ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingDeadLetterLedger:
    """The record of a pending dead letter ledger and its current status."""

    code: str
    title: str
    pinned: bool
    archived: bool
    batch_size: int
    capacity: int
    sample_rate: float
    weight: float
    column: str
    status: PendingDeadLetterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeadLetterLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingDeadLetterLedgerStatus) -> bool:
        match self.status:
            case PendingDeadLetterLedgerStatus.PLANNED:
                match next_:
                    case PendingDeadLetterLedgerStatus.IN_PROGRESS:
                        return True
                return False
            case PendingDeadLetterLedgerStatus.SCHEDULED:
                return next_ == PendingDeadLetterLedgerStatus.COMPLETED or next_ == PendingDeadLetterLedgerStatus.CANCELLED
            case PendingDeadLetterLedgerStatus.IN_PROGRESS:
                return next_ == PendingDeadLetterLedgerStatus.CANCELLED
            case PendingDeadLetterLedgerStatus.COMPLETED:
                match next_:
                    case PendingDeadLetterLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDeadLetterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dead letter ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending dead letter ledger'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.weight - self.sample_rate, 2)

    def copy(self) -> PendingDeadLetterLedger:
        return PendingDeadLetterLedger(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            archived=self.archived,
            batch_size=self.batch_size,
            capacity=self.capacity,
            sample_rate=self.sample_rate,
            weight=self.weight,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_dead_letter_ledger(code: str, title: str) -> PendingDeadLetterLedger:
    """Starts a pending dead letter ledger in status planned."""
    return PendingDeadLetterLedger(
        code=code,
        title=title,
        pinned=False,
        archived=False,
        batch_size=0,
        capacity=0,
        sample_rate=0.0,
        weight=0.0,
        column="",
        status=PendingDeadLetterLedgerStatus.PLANNED,
    )


class PendingDeadLetterLedgerRule(Protocol):
    """A rule a pending dead letter ledger must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeadLetterLedger) -> list[str]: ...


@dataclass
class PendingDeadLetterLedgerRequiredTitleRule:
    message: str

    def check(self, item: PendingDeadLetterLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterLedgerRequiredCodeRule:
    message: str

    def check(self, item: PendingDeadLetterLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterLedgerCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeadLetterLedger) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDeadLetterLedgerRequiredColumnRule:
    message: str

    def check(self, item: PendingDeadLetterLedger) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeadLetterLedgerColumnLengthRule:
    max_length: int

    def check(self, item: PendingDeadLetterLedger) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeadLetterLedgerValidator:
    """Runs every rule of a pending dead letter ledger."""

    rules: list[PendingDeadLetterLedgerRule]

    def validate(self, item: PendingDeadLetterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDeadLetterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeadLetterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_dead_letter_ledger_validator() -> PendingDeadLetterLedgerValidator:
    return PendingDeadLetterLedgerValidator(
        rules=[PendingDeadLetterLedgerRequiredTitleRule(message="pending dead letter ledger needs a value"), PendingDeadLetterLedgerRequiredCodeRule(message="pending dead letter ledger needs a value"), PendingDeadLetterLedgerCapacityRangeRule(min=80, max=120), PendingDeadLetterLedgerRequiredColumnRule(message="pending dead letter ledger needs a value"), PendingDeadLetterLedgerColumnLengthRule(max_length=120)],
    )


class PendingDeadLetterLedgerStore(Protocol):
    """Keeps pending dead letter ledgers by code."""

    def find(self, code: str) -> PendingDeadLetterLedger | None: ...

    def save(self, item: PendingDeadLetterLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeadLetterLedger]: ...


@dataclass
class MemoryPendingDeadLetterLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeadLetterLedger]
    order: list[str]

    def find(self, code: str) -> PendingDeadLetterLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeadLetterLedger) -> None:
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

    def list(self) -> list[PendingDeadLetterLedger]:
        out: list[PendingDeadLetterLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_dead_letter_ledger_store() -> PendingDeadLetterLedgerStore:
    return MemoryPendingDeadLetterLedgerStore(items={}, order=[])


@dataclass
class CachedPendingDeadLetterLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeadLetterLedgerStore
    entries: dict[str, PendingDeadLetterLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeadLetterLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeadLetterLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeadLetterLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeadLetterLedger]:
        return self.inner.list()


def new_cached_pending_dead_letter_ledger_store(
    inner: MemoryPendingDeadLetterLedgerStore,
    ttl: int,
    clock: Clock,
) -> PendingDeadLetterLedgerStore:
    return CachedPendingDeadLetterLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeadLetterLedgerQuery:
    """Selects pending dead letter ledgers. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeadLetterLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeadLetterLedger]) -> list[PendingDeadLetterLedger]:
        matched: list[PendingDeadLetterLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_dead_letter_ledgers(
    store: PendingDeadLetterLedgerStore,
    query: PendingDeadLetterLedgerQuery,
) -> list[PendingDeadLetterLedger]:
    return query.apply(store.list())


class PendingDeadLetterLedgerStep(Protocol):
    """One step of the pending dead letter ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float: ...


@dataclass
class CapPendingDeadLetterLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingDeadLetterLedgerWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredPendingDeadLetterLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingDeadLetterLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingDeadLetterLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingDeadLetterLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDeadLetterLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingDeadLetterLedgerEngine:
    """Runs the pending dead letter ledger steps in order and keeps a trace of each."""

    steps: list[PendingDeadLetterLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingDeadLetterLedger) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDeadLetterLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_dead_letter_ledger_engine(flags: Registry) -> PendingDeadLetterLedgerEngine:
    return PendingDeadLetterLedgerEngine(
        steps=[CapPendingDeadLetterLedgerAdjuster(cap=16498.0), PendingDeadLetterLedgerWeightOffsetAdjuster(weight=0.64), TieredPendingDeadLetterLedgerAdjuster(bounds=[3513.0, 8663.0], rates=[0.84, 1.06]), MinimumPendingDeadLetterLedgerAdjuster(minimum=2.5), PercentPendingDeadLetterLedgerAdjuster(percent=9.5), FlaggedPendingDeadLetterLedgerAdjuster(flags=flags, flag="pending-dead-letter-ledger-global", percent=0.3)],
        trace=[],
        floor=1.8,
        ceiling=19381.9,
    )


@dataclass
class PendingDeadLetterLedgerReport:
    """Totals of pending dead letter ledgers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_pending_dead_letter_ledger_report(
    title: str,
    items: list[PendingDeadLetterLedger],
    clock: Clock,
) -> PendingDeadLetterLedgerReport:
    groups: dict[str, list[PendingDeadLetterLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDeadLetterLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return PendingDeadLetterLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingDeadLetterLedgerService:
    """Moves pending dead letter ledgers through their life cycle and keeps a journal of what it did."""

    store: PendingDeadLetterLedgerStore
    validator: PendingDeadLetterLedgerValidator
    clock: Clock
    journal: list[str]
    engine: PendingDeadLetterLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dead letter ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDeadLetterLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dead letter ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDeadLetterLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending dead letter ledger {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_pending_dead_letter_ledger_service(
    store: PendingDeadLetterLedgerStore,
    clock: Clock,
    flags: Registry,
) -> PendingDeadLetterLedgerService:
    return PendingDeadLetterLedgerService(
        store=store,
        validator=default_pending_dead_letter_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_dead_letter_ledger_engine(flags),
    )


def pending_dead_letter_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_dead_letter_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_dead_letter_ledger(score: float) -> str:
    """Names the band a pending dead letter ledger score falls in."""
    if score < 17.5:
        return "medium"
    if score < 58.8:
        return "minimal"
    if score < 92.3:
        return "low"
    if score < 94.2:
        return "high"
    return "watch"


def pending_dead_letter_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86794.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86794.0:
            break
        spent += amount
        accepted += 1
    return accepted
