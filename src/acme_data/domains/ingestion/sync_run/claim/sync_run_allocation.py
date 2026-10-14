"""Sync run allocations: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunAllocationStatus(StrEnum):
    """Where a sync run allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunAllocation:
    """The record of a sync run allocation and its current status."""

    code: str
    label: str
    cost: float
    category: str
    revision: int
    country: str
    watermark: int
    attributes: dict[str, str]
    status: SyncRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunAllocationStatus) -> bool:
        match self.status:
            case SyncRunAllocationStatus.IDLE:
                return next_ == SyncRunAllocationStatus.WARMING or next_ == SyncRunAllocationStatus.DRAINING
            case SyncRunAllocationStatus.WARMING:
                match next_:
                    case SyncRunAllocationStatus.STOPPED:
                        return True
                return False
            case SyncRunAllocationStatus.READY:
                match next_:
                    case SyncRunAllocationStatus.DRAINING | SyncRunAllocationStatus.STOPPED:
                        return True
                return False
            case SyncRunAllocationStatus.DRAINING:
                match next_:
                    case SyncRunAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'sync run allocation'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.watermark) - self.cost, 2)

    def copy(self) -> SyncRunAllocation:
        return SyncRunAllocation(
            code=self.code,
            label=self.label,
            cost=self.cost,
            category=self.category,
            revision=self.revision,
            country=self.country,
            watermark=self.watermark,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_sync_run_allocation(code: str, label: str) -> SyncRunAllocation:
    """Starts a sync run allocation in status idle."""
    return SyncRunAllocation(
        code=code,
        label=label,
        cost=0.0,
        category="",
        revision=0,
        country="",
        watermark=0,
        attributes={},
        status=SyncRunAllocationStatus.IDLE,
    )


class SyncRunAllocationRule(Protocol):
    """A rule a sync run allocation must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunAllocation) -> list[str]: ...


@dataclass
class SyncRunAllocationCountryLengthRule:
    max_length: int

    def check(self, item: SyncRunAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunAllocationRequiredLabelRule:
    message: str

    def check(self, item: SyncRunAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunAllocationCostRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunAllocation) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunAllocationAllowedCountryRule:
    allowed: list[str]

    def check(self, item: SyncRunAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is below minimum"]
        return []


@dataclass
class SyncRunAllocationValidator:
    """Runs every rule of a sync run allocation."""

    rules: list[SyncRunAllocationRule]

    def validate(self, item: SyncRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_allocation_validator() -> SyncRunAllocationValidator:
    return SyncRunAllocationValidator(
        rules=[SyncRunAllocationCountryLengthRule(max_length=255), SyncRunAllocationRequiredLabelRule(message="sync run allocation needs this field"), SyncRunAllocationCostRangeRule(min=4.0, max=4368.2), SyncRunAllocationAllowedCountryRule(allowed=["adaptive"])],
    )


class SyncRunAllocationStore(Protocol):
    """Keeps sync run allocations by code."""

    def find(self, code: str) -> SyncRunAllocation | None: ...

    def save(self, item: SyncRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunAllocation]: ...


@dataclass
class MemorySyncRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunAllocation]
    order: list[str]

    def find(self, code: str) -> SyncRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunAllocation) -> None:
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

    def list(self) -> list[SyncRunAllocation]:
        out: list[SyncRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_allocation_store() -> SyncRunAllocationStore:
    return MemorySyncRunAllocationStore(items={}, order=[])


@dataclass
class CachedSyncRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunAllocationStore
    entries: dict[str, SyncRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunAllocation]:
        return self.inner.list()


def new_cached_sync_run_allocation_store(
    inner: MemorySyncRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> SyncRunAllocationStore:
    return CachedSyncRunAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunAllocationQuery:
    """Selects sync run allocations. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunAllocation]) -> list[SyncRunAllocation]:
        matched: list[SyncRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_allocations(
    store: SyncRunAllocationStore,
    query: SyncRunAllocationQuery,
) -> list[SyncRunAllocation]:
    return query.apply(store.list())


@dataclass
class SyncRunAllocationReport:
    """Totals of sync run allocations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_sync_run_allocation_report(
    title: str,
    items: list[SyncRunAllocation],
    clock: Clock,
) -> SyncRunAllocationReport:
    groups: dict[str, list[SyncRunAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SyncRunAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SyncRunAllocationManager:
    """Moves sync run allocations through their life cycle and keeps a journal of what it did."""

    store: SyncRunAllocationStore
    validator: SyncRunAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_sync_run_allocation_manager(store: SyncRunAllocationStore, clock: Clock) -> SyncRunAllocationManager:
    return SyncRunAllocationManager(
        store=store,
        validator=default_sync_run_allocation_validator(),
        clock=clock,
        journal=[],
    )


def probe_sync_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def sync_run_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_sync_run_allocation(score: float) -> str:
    """Names the band a sync run allocation score falls in."""
    if score < 2.7:
        return "elevated"
    if score < 6.5:
        return "low"
    if score < 19.8:
        return "watch"
    return "critical"
