"""Warehouse credit rollups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditRollupStatus(StrEnum):
    """Where a warehouse credit rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WarehouseCreditRollup:
    """The record of a warehouse credit rollup and its current status."""

    code: str
    name: str
    ends_at: int
    batch_size: int
    ceiling: float
    archived: bool
    version: int
    quantity: int
    channel: str
    label: str
    cost: float
    status: WarehouseCreditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditRollupStatus) -> bool:
        match self.status:
            case WarehouseCreditRollupStatus.PLANNED:
                match next_:
                    case WarehouseCreditRollupStatus.COMPLETED:
                        return True
                return False
            case WarehouseCreditRollupStatus.SCHEDULED:
                match next_:
                    case WarehouseCreditRollupStatus.COMPLETED:
                        return True
                return False
            case WarehouseCreditRollupStatus.IN_PROGRESS:
                match next_:
                    case WarehouseCreditRollupStatus.COMPLETED | WarehouseCreditRollupStatus.CANCELLED:
                        return True
                return False
            case WarehouseCreditRollupStatus.COMPLETED:
                return next_ == WarehouseCreditRollupStatus.CANCELLED
        return False

    def move_to(self, next_: WarehouseCreditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.ends_at) + float(self.version), 2)

    def copy(self) -> WarehouseCreditRollup:
        return WarehouseCreditRollup(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            archived=self.archived,
            version=self.version,
            quantity=self.quantity,
            channel=self.channel,
            label=self.label,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_warehouse_credit_rollup(code: str, name: str) -> WarehouseCreditRollup:
    """Starts a warehouse credit rollup in status planned."""
    return WarehouseCreditRollup(
        code=code,
        name=name,
        ends_at=0,
        batch_size=0,
        ceiling=0.0,
        archived=False,
        version=0,
        quantity=0,
        channel="",
        label="",
        cost=0.0,
        status=WarehouseCreditRollupStatus.PLANNED,
    )


class WarehouseCreditRollupRule(Protocol):
    """A rule a warehouse credit rollup must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditRollup) -> list[str]: ...


@dataclass
class WarehouseCreditRollupRequiredNameRule:
    message: str

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRollupEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditRollupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditRollupArchivedGuardRule:
    limit: int

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        if item.archived and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class WarehouseCreditRollupCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditRollupNameLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditRollupValidator:
    """Runs every rule of a warehouse credit rollup."""

    rules: list[WarehouseCreditRollupRule]

    def validate(self, item: WarehouseCreditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_rollup_validator() -> WarehouseCreditRollupValidator:
    return WarehouseCreditRollupValidator(
        rules=[WarehouseCreditRollupRequiredNameRule(message="warehouse credit rollup needs a value"), WarehouseCreditRollupEndsAtRangeRule(min=3600, max=86400), WarehouseCreditRollupCeilingRangeRule(min=8.4, max=4860.3), WarehouseCreditRollupArchivedGuardRule(limit=16), WarehouseCreditRollupCodePrefixRule(prefix="Q"), WarehouseCreditRollupNameLengthRule(max_length=80)],
    )


class WarehouseCreditRollupStore(Protocol):
    """Keeps warehouse credit rollups by code."""

    def find(self, code: str) -> WarehouseCreditRollup | None: ...

    def save(self, item: WarehouseCreditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditRollup]: ...


@dataclass
class MemoryWarehouseCreditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditRollup]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditRollup) -> None:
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

    def list(self) -> list[WarehouseCreditRollup]:
        out: list[WarehouseCreditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_rollup_store() -> WarehouseCreditRollupStore:
    return MemoryWarehouseCreditRollupStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditRollupStore
    entries: dict[str, WarehouseCreditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditRollup]:
        return self.inner.list()


def new_cached_warehouse_credit_rollup_store(
    inner: MemoryWarehouseCreditRollupStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditRollupStore:
    return CachedWarehouseCreditRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditRollupQuery:
    """Selects warehouse credit rollups. Empty fields match all."""

    channel: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditRollup]) -> list[WarehouseCreditRollup]:
        matched: list[WarehouseCreditRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_rollups(
    store: WarehouseCreditRollupStore,
    query: WarehouseCreditRollupQuery,
) -> list[WarehouseCreditRollup]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditRollupReport:
    """Totals of warehouse credit rollups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_warehouse_credit_rollup_report(
    title: str,
    items: list[WarehouseCreditRollup],
    clock: Clock,
) -> WarehouseCreditRollupReport:
    groups: dict[str, list[WarehouseCreditRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return WarehouseCreditRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WarehouseCreditRollupManager:
    """Moves warehouse credit rollups through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditRollupStore
    validator: WarehouseCreditRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_warehouse_credit_rollup_manager(
    store: WarehouseCreditRollupStore,
    clock: Clock,
) -> WarehouseCreditRollupManager:
    return WarehouseCreditRollupManager(
        store=store,
        validator=default_warehouse_credit_rollup_validator(),
        clock=clock,
        journal=[],
    )


def normalize_warehouse_credit_rollup_code(code: str) -> str:
    """Puts a warehouse credit rollup code in its canonical WCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCR-"):
        return clean
    return f"WCR-{clean.replace(' ', '-')}"


def merge_warehouse_credit_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_warehouse_credit_rollup(score: float) -> str:
    """Names the band a warehouse credit rollup score falls in."""
    if score < 12.8:
        return "high"
    if score < 71.3:
        return "watch"
    if score < 99.2:
        return "ok"
    return "elevated"
