"""Chargeback cycles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackCycleStatus(StrEnum):
    """Where a chargeback cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackCycle:
    """One chargeback cycle, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    unit: str
    updated_at: int
    amount: float
    sequence: int
    grace_days: int
    schema_version: int
    status: ChargebackCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackCycleStatus) -> bool:
        match self.status:
            case ChargebackCycleStatus.PLANNED:
                match next_:
                    case ChargebackCycleStatus.COMPLETED:
                        return True
                return False
            case ChargebackCycleStatus.SCHEDULED:
                match next_:
                    case ChargebackCycleStatus.CANCELLED:
                        return True
                return False
            case ChargebackCycleStatus.IN_PROGRESS:
                match next_:
                    case ChargebackCycleStatus.COMPLETED | ChargebackCycleStatus.CANCELLED:
                        return True
                return False
            case ChargebackCycleStatus.COMPLETED:
                return next_ == ChargebackCycleStatus.CANCELLED
        return False

    def move_to(self, next_: ChargebackCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'chargeback cycle'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.grace_days) + self.amount, 2)

    def copy(self) -> ChargebackCycle:
        return ChargebackCycle(
            code=self.code,
            label=self.label,
            discount=self.discount,
            unit=self.unit,
            updated_at=self.updated_at,
            amount=self.amount,
            sequence=self.sequence,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_chargeback_cycle(code: str, label: str) -> ChargebackCycle:
    """Starts a chargeback cycle in status planned."""
    return ChargebackCycle(
        code=code,
        label=label,
        discount=0.0,
        unit="",
        updated_at=0,
        amount=0.0,
        sequence=0,
        grace_days=0,
        schema_version=0,
        status=ChargebackCycleStatus.PLANNED,
    )


class ChargebackCycleRule(Protocol):
    """A rule a chargeback cycle must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackCycle) -> list[str]: ...


@dataclass
class ChargebackCycleRequiredCodeRule:
    message: str

    def check(self, item: ChargebackCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackCycleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackCycle) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ChargebackCycleCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackCycleValidator:
    """Runs every rule of a chargeback cycle."""

    rules: list[ChargebackCycleRule]

    def validate(self, item: ChargebackCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_cycle_validator() -> ChargebackCycleValidator:
    return ChargebackCycleValidator(
        rules=[ChargebackCycleRequiredCodeRule(message="chargeback cycle needs an entry"), ChargebackCycleDiscountRangeRule(min=1.4, max=2593.8), ChargebackCycleCodeLengthRule(max_length=3600)],
    )


class ChargebackCycleStore(Protocol):
    """Keeps chargeback cycles by code."""

    def find(self, code: str) -> ChargebackCycle | None: ...

    def save(self, item: ChargebackCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackCycle]: ...


@dataclass
class MemoryChargebackCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackCycle]
    order: list[str]

    def find(self, code: str) -> ChargebackCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackCycle) -> None:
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

    def list(self) -> list[ChargebackCycle]:
        out: list[ChargebackCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_cycle_store() -> ChargebackCycleStore:
    return MemoryChargebackCycleStore(items={}, order=[])


@dataclass
class CachedChargebackCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackCycleStore
    entries: dict[str, ChargebackCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackCycle]:
        return self.inner.list()


def new_cached_chargeback_cycle_store(
    inner: MemoryChargebackCycleStore,
    ttl: int,
    clock: Clock,
) -> ChargebackCycleStore:
    return CachedChargebackCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackCycleQuery:
    """Selects chargeback cycles. Empty fields match all."""

    unit: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackCycle]) -> list[ChargebackCycle]:
        matched: list[ChargebackCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_cycles(store: ChargebackCycleStore, query: ChargebackCycleQuery) -> list[ChargebackCycle]:
    return query.apply(store.list())


@dataclass
class ChargebackCycleView:
    """How screens and exports show a chargeback cycle."""

    code: str
    label: str
    discount: str
    unit: str
    updated_at: str
    amount: str
    sequence: str
    grace_days: str
    schema_version: str
    status_label: str


def to_chargeback_cycle_view(item: ChargebackCycle) -> ChargebackCycleView:
    return ChargebackCycleView(
        code=truncate(item.code, 120),
        label=item.label,
        discount=format(item.discount, ".2f"),
        unit=item.unit,
        updated_at=str(item.updated_at),
        amount=format(item.amount, ".2f"),
        sequence=str(item.sequence),
        grace_days=str(item.grace_days),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_cycle_views(items: list[ChargebackCycle]) -> list[ChargebackCycleView]:
    views: list[ChargebackCycleView] = []
    for item in items:
        views.append(to_chargeback_cycle_view(item))
    return views


def sum_chargeback_cycle_view(view: ChargebackCycleView) -> float:
    parsed_discount = float(view.discount)
    parsed_updated_at = int(view.updated_at)
    parsed_amount = float(view.amount)
    return parsed_discount + float(parsed_updated_at) + parsed_amount


@dataclass
class ChargebackCycleReport:
    """Totals of chargeback cycles by unit."""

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


def build_chargeback_cycle_report(title: str, items: list[ChargebackCycle], clock: Clock) -> ChargebackCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackCycleCoordinator:
    """Moves chargeback cycles through their life cycle and keeps a journal of what it did."""

    store: ChargebackCycleStore
    validator: ChargebackCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_chargeback_cycle_coordinator(store: ChargebackCycleStore, clock: Clock) -> ChargebackCycleCoordinator:
    return ChargebackCycleCoordinator(
        store=store,
        validator=default_chargeback_cycle_validator(),
        clock=clock,
        journal=[],
    )


def chargeback_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def chargeback_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
