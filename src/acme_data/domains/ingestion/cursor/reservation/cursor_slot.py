"""Cursor slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorSlotStatus(StrEnum):
    """Where a cursor slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CursorSlot:
    """A cursor slot. Its code is unique within a tenant."""

    code: str
    name: str
    duration_minutes: int
    grace_days: int
    window_days: int
    discount: float
    amount: float
    row_count: int
    partition: str
    status: CursorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CursorSlotStatus) -> bool:
        match self.status:
            case CursorSlotStatus.PLANNED:
                return next_ == CursorSlotStatus.SCHEDULED or next_ == CursorSlotStatus.IN_PROGRESS
            case CursorSlotStatus.SCHEDULED:
                return next_ == CursorSlotStatus.CANCELLED
            case CursorSlotStatus.IN_PROGRESS:
                match next_:
                    case CursorSlotStatus.COMPLETED | CursorSlotStatus.CANCELLED:
                        return True
                return False
            case CursorSlotStatus.COMPLETED:
                return next_ == CursorSlotStatus.CANCELLED
        return False

    def move_to(self, next_: CursorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_load(self) -> float:
        return round(float(self.grace_days) * float(self.window_days), 2)

    def copy(self) -> CursorSlot:
        return CursorSlot(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            grace_days=self.grace_days,
            window_days=self.window_days,
            discount=self.discount,
            amount=self.amount,
            row_count=self.row_count,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_slot(code: str, name: str) -> CursorSlot:
    """Starts a cursor slot in status planned."""
    return CursorSlot(
        code=code,
        name=name,
        duration_minutes=0,
        grace_days=0,
        window_days=0,
        discount=0.0,
        amount=0.0,
        row_count=0,
        partition="",
        status=CursorSlotStatus.PLANNED,
    )


class CursorSlotRule(Protocol):
    """A rule a cursor slot must pass. Check returns its problems, or none."""

    def check(self, item: CursorSlot) -> list[str]: ...


@dataclass
class CursorSlotRequiredNameRule:
    message: str

    def check(self, item: CursorSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorSlotNameLengthRule:
    max_length: int

    def check(self, item: CursorSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorSlotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CursorSlot) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorSlotValidator:
    """Runs every rule of a cursor slot."""

    rules: list[CursorSlotRule]

    def validate(self, item: CursorSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CursorSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_slot_validator() -> CursorSlotValidator:
    return CursorSlotValidator(
        rules=[CursorSlotRequiredNameRule(message="cursor slot needs a value"), CursorSlotNameLengthRule(max_length=255), CursorSlotGraceDaysRangeRule(min=64, max=1000)],
    )


class CursorSlotStore(Protocol):
    """Keeps cursor slots by code."""

    def find(self, code: str) -> CursorSlot | None: ...

    def save(self, item: CursorSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorSlot]: ...


@dataclass
class MemoryCursorSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorSlot]
    order: list[str]

    def find(self, code: str) -> CursorSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorSlot) -> None:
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

    def list(self) -> list[CursorSlot]:
        out: list[CursorSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_slot_store() -> CursorSlotStore:
    return MemoryCursorSlotStore(items={}, order=[])


@dataclass
class CachedCursorSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorSlotStore
    entries: dict[str, CursorSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorSlot]:
        return self.inner.list()


def new_cached_cursor_slot_store(inner: MemoryCursorSlotStore, ttl: int, clock: Clock) -> CursorSlotStore:
    return CachedCursorSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorSlotQuery:
    """Selects cursor slots. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorSlot]) -> list[CursorSlot]:
        matched: list[CursorSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_slots(store: CursorSlotStore, query: CursorSlotQuery) -> list[CursorSlot]:
    return query.apply(store.list())


@dataclass
class CursorSlotReport:
    """Totals of cursor slots by name."""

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


def build_cursor_slot_report(title: str, items: list[CursorSlot], clock: Clock) -> CursorSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return CursorSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorSlotManager:
    """Moves cursor slots through their life cycle and keeps a journal of what it did."""

    store: CursorSlotStore
    validator: CursorSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorSlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_cursor_slot_manager(store: CursorSlotStore, clock: Clock) -> CursorSlotManager:
    return CursorSlotManager(store=store, validator=default_cursor_slot_validator(), clock=clock, journal=[])


def cursor_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_cursor_slot_code(code: str) -> str:
    """Puts a cursor slot code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def probe_cursor_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
