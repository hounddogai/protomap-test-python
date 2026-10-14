"""Lenient cache entry cycles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCacheEntryCycleStatus(StrEnum):
    """Where a lenient cache entry cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientCacheEntryCycle:
    """A lenient cache entry cycle. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    cost: float
    sequence: int
    amount: float
    partition: str
    expires_at: int
    margin: float
    starts_at: int
    schema_version: int
    status: LenientCacheEntryCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryCycleStatus) -> bool:
        match self.status:
            case LenientCacheEntryCycleStatus.CREATED:
                match next_:
                    case LenientCacheEntryCycleStatus.VALIDATED | LenientCacheEntryCycleStatus.PUBLISHED:
                        return True
                return False
            case LenientCacheEntryCycleStatus.VALIDATED:
                match next_:
                    case LenientCacheEntryCycleStatus.PUBLISHED | LenientCacheEntryCycleStatus.RETIRED:
                        return True
                return False
            case LenientCacheEntryCycleStatus.PUBLISHED:
                return next_ == LenientCacheEntryCycleStatus.RETIRED
        return False

    def move_to(self, next_: LenientCacheEntryCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(self.amount - float(self.expires_at), 2)

    def copy(self) -> LenientCacheEntryCycle:
        return LenientCacheEntryCycle(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            cost=self.cost,
            sequence=self.sequence,
            amount=self.amount,
            partition=self.partition,
            expires_at=self.expires_at,
            margin=self.margin,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_cache_entry_cycle(code: str, name: str) -> LenientCacheEntryCycle:
    """Starts a lenient cache entry cycle in status created."""
    return LenientCacheEntryCycle(
        code=code,
        name=name,
        capacity=0,
        cost=0.0,
        sequence=0,
        amount=0.0,
        partition="",
        expires_at=0,
        margin=0.0,
        starts_at=0,
        schema_version=0,
        status=LenientCacheEntryCycleStatus.CREATED,
    )


class LenientCacheEntryCycleRule(Protocol):
    """A rule a lenient cache entry cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryCycle) -> list[str]: ...


@dataclass
class LenientCacheEntryCycleRequiredPartitionRule:
    message: str

    def check(self, item: LenientCacheEntryCycle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: LenientCacheEntryCycle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCacheEntryCycleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LenientCacheEntryCycle) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientCacheEntryCycleValidator:
    """Runs every rule of a lenient cache entry cycle."""

    rules: list[LenientCacheEntryCycleRule]

    def validate(self, item: LenientCacheEntryCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientCacheEntryCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_cycle_validator() -> LenientCacheEntryCycleValidator:
    return LenientCacheEntryCycleValidator(
        rules=[LenientCacheEntryCycleRequiredPartitionRule(message="lenient cache entry cycle needs this field"), LenientCacheEntryCycleAmountRangeRule(min=9.9, max=839.3), LenientCacheEntryCycleCapacityRangeRule(min=80, max=255)],
    )


class LenientCacheEntryCycleStore(Protocol):
    """Keeps lenient cache entry cycles by code."""

    def find(self, code: str) -> LenientCacheEntryCycle | None: ...

    def save(self, item: LenientCacheEntryCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCacheEntryCycle]: ...


@dataclass
class MemoryLenientCacheEntryCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCacheEntryCycle]
    order: list[str]

    def find(self, code: str) -> LenientCacheEntryCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCacheEntryCycle) -> None:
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

    def list(self) -> list[LenientCacheEntryCycle]:
        out: list[LenientCacheEntryCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cache_entry_cycle_store() -> LenientCacheEntryCycleStore:
    return MemoryLenientCacheEntryCycleStore(items={}, order=[])


@dataclass
class CachedLenientCacheEntryCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCacheEntryCycleStore
    entries: dict[str, LenientCacheEntryCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCacheEntryCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCacheEntryCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCacheEntryCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCacheEntryCycle]:
        return self.inner.list()


def new_cached_lenient_cache_entry_cycle_store(
    inner: MemoryLenientCacheEntryCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientCacheEntryCycleStore:
    return CachedLenientCacheEntryCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCacheEntryCycleQuery:
    """Selects lenient cache entry cycles. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCacheEntryCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCacheEntryCycle]) -> list[LenientCacheEntryCycle]:
        matched: list[LenientCacheEntryCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cache_entry_cycles(
    store: LenientCacheEntryCycleStore,
    query: LenientCacheEntryCycleQuery,
) -> list[LenientCacheEntryCycle]:
    return query.apply(store.list())


@dataclass
class LenientCacheEntryCycleView:
    """How screens and exports show a lenient cache entry cycle."""

    code: str
    name: str
    capacity_text: str
    cost: str
    sequence_text: str
    amount: str
    partition_text: str
    expires_at_text: str
    margin: str
    starts_at: str
    schema_version: str
    status_label: str


def to_lenient_cache_entry_cycle_view(item: LenientCacheEntryCycle) -> LenientCacheEntryCycleView:
    return LenientCacheEntryCycleView(
        code=item.code,
        name=truncate(item.name, 64),
        capacity_text=str(item.capacity),
        cost=format(item.cost, ".2f"),
        sequence_text=str(item.sequence),
        amount=format(item.amount, ".2f"),
        partition_text=truncate(item.partition, 64),
        expires_at_text=str(item.expires_at),
        margin=format(item.margin, ".2f"),
        starts_at=str(item.starts_at),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cache_entry_cycle_views(items: list[LenientCacheEntryCycle]) -> list[LenientCacheEntryCycleView]:
    views: list[LenientCacheEntryCycleView] = []
    for item in items:
        views.append(to_lenient_cache_entry_cycle_view(item))
    return views


def sum_lenient_cache_entry_cycle_view(view: LenientCacheEntryCycleView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_cost = float(view.cost)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_capacity) + parsed_cost + float(parsed_sequence)


@dataclass
class LenientCacheEntryCycleReport:
    """Totals of lenient cache entry cycles by name."""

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


def build_lenient_cache_entry_cycle_report(
    title: str,
    items: list[LenientCacheEntryCycle],
    clock: Clock,
) -> LenientCacheEntryCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientCacheEntryCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientCacheEntryCycleService:
    """Moves lenient cache entry cycles through their life cycle and keeps a journal of what it did."""

    store: LenientCacheEntryCycleStore
    validator: LenientCacheEntryCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientCacheEntryCycleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient cache entry cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientCacheEntryCycleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_cache_entry_cycle_service(
    store: LenientCacheEntryCycleStore,
    clock: Clock,
) -> LenientCacheEntryCycleService:
    return LenientCacheEntryCycleService(
        store=store,
        validator=default_lenient_cache_entry_cycle_validator(),
        clock=clock,
        journal=[],
    )


def lenient_cache_entry_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_cache_entry_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-cache-entry-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
