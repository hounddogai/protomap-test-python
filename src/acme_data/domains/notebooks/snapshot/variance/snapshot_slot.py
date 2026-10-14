"""Snapshot slots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotSlotStatus(StrEnum):
    """Where a snapshot slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotSlot:
    """The record of a snapshot slot and its current status."""

    code: str
    name: str
    active: bool
    duration_minutes: int
    budget: float
    source: str
    owner_id: str
    status: SnapshotSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotSlotStatus) -> bool:
        match self.status:
            case SnapshotSlotStatus.DRAFT:
                return next_ == SnapshotSlotStatus.PENDING or next_ == SnapshotSlotStatus.SUSPENDED
            case SnapshotSlotStatus.PENDING:
                match next_:
                    case SnapshotSlotStatus.ACTIVE | SnapshotSlotStatus.CLOSED:
                        return True
                return False
            case SnapshotSlotStatus.ACTIVE:
                match next_:
                    case SnapshotSlotStatus.SUSPENDED | SnapshotSlotStatus.CLOSED:
                        return True
                return False
            case SnapshotSlotStatus.SUSPENDED:
                match next_:
                    case SnapshotSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) + self.budget, 2)

    def copy(self) -> SnapshotSlot:
        return SnapshotSlot(
            code=self.code,
            name=self.name,
            active=self.active,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            source=self.source,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_slot(code: str, name: str) -> SnapshotSlot:
    """Starts a snapshot slot in status draft."""
    return SnapshotSlot(
        code=code,
        name=name,
        active=False,
        duration_minutes=0,
        budget=0.0,
        source="",
        owner_id="",
        status=SnapshotSlotStatus.DRAFT,
    )


class SnapshotSlotRule(Protocol):
    """A rule a snapshot slot must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotSlot) -> list[str]: ...


@dataclass
class SnapshotSlotActiveGuardRule:
    limit: int

    def check(self, item: SnapshotSlot) -> list[str]:
        if item.active and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while active"]
        return []


@dataclass
class SnapshotSlotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotSlot) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotSlotRequiredSourceRule:
    message: str

    def check(self, item: SnapshotSlot) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotSlotValidator:
    """Runs every rule of a snapshot slot."""

    rules: list[SnapshotSlotRule]

    def validate(self, item: SnapshotSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_slot_validator() -> SnapshotSlotValidator:
    return SnapshotSlotValidator(
        rules=[SnapshotSlotActiveGuardRule(limit=86400), SnapshotSlotBudgetRangeRule(min=0.0, max=1046.0), SnapshotSlotRequiredSourceRule(message="snapshot slot needs a value")],
    )


class SnapshotSlotStore(Protocol):
    """Keeps snapshot slots by code."""

    def find(self, code: str) -> SnapshotSlot | None: ...

    def save(self, item: SnapshotSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotSlot]: ...


@dataclass
class MemorySnapshotSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotSlot]
    order: list[str]

    def find(self, code: str) -> SnapshotSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotSlot) -> None:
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

    def list(self) -> list[SnapshotSlot]:
        out: list[SnapshotSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_slot_store() -> SnapshotSlotStore:
    return MemorySnapshotSlotStore(items={}, order=[])


@dataclass
class CachedSnapshotSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotSlotStore
    entries: dict[str, SnapshotSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotSlot]:
        return self.inner.list()


def new_cached_snapshot_slot_store(inner: MemorySnapshotSlotStore, ttl: int, clock: Clock) -> SnapshotSlotStore:
    return CachedSnapshotSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotSlotQuery:
    """Selects snapshot slots. Empty fields match all."""

    source: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotSlot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotSlot]) -> list[SnapshotSlot]:
        matched: list[SnapshotSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_slots(store: SnapshotSlotStore, query: SnapshotSlotQuery) -> list[SnapshotSlot]:
    return query.apply(store.list())


@dataclass
class SnapshotSlotReport:
    """Totals of snapshot slots by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_snapshot_slot_report(title: str, items: list[SnapshotSlot], clock: Clock) -> SnapshotSlotReport:
    groups: dict[str, list[SnapshotSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return SnapshotSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotSlotManager:
    """Moves snapshot slots through their life cycle and keeps a journal of what it did."""

    store: SnapshotSlotStore
    validator: SnapshotSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_snapshot_slot_manager(store: SnapshotSlotStore, clock: Clock) -> SnapshotSlotManager:
    return SnapshotSlotManager(store=store, validator=default_snapshot_slot_validator(), clock=clock, journal=[])


def normalize_snapshot_slot_code(code: str) -> str:
    """Puts a snapshot slot code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def snapshot_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def snapshot_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
