"""Snapshot groups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotGroupStatus(StrEnum):
    """Where a snapshot group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotGroup:
    """A snapshot group. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    notes: str
    limit: int
    partition: str
    row_count: int
    starts_at: int
    status: SnapshotGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotGroupStatus) -> bool:
        match self.status:
            case SnapshotGroupStatus.NEW:
                match next_:
                    case SnapshotGroupStatus.RUNNING:
                        return True
                return False
            case SnapshotGroupStatus.QUEUED:
                match next_:
                    case SnapshotGroupStatus.FAILED:
                        return True
                return False
            case SnapshotGroupStatus.RUNNING:
                return next_ == SnapshotGroupStatus.DONE
            case SnapshotGroupStatus.DONE:
                match next_:
                    case SnapshotGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.starts_at) + float(self.row_count), 2)

    def copy(self) -> SnapshotGroup:
        return SnapshotGroup(
            code=self.code,
            name=self.name,
            label=self.label,
            notes=self.notes,
            limit=self.limit,
            partition=self.partition,
            row_count=self.row_count,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_group(code: str, name: str) -> SnapshotGroup:
    """Starts a snapshot group in status new."""
    return SnapshotGroup(
        code=code,
        name=name,
        label="",
        notes="",
        limit=0,
        partition="",
        row_count=0,
        starts_at=0,
        status=SnapshotGroupStatus.NEW,
    )


class SnapshotGroupRule(Protocol):
    """A rule a snapshot group must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotGroup) -> list[str]: ...


@dataclass
class SnapshotGroupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotGroup) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class SnapshotGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SnapshotGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class SnapshotGroupLimitRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotGroup) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotGroupNameLengthRule:
    max_length: int

    def check(self, item: SnapshotGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotGroupCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotGroupValidator:
    """Runs every rule of a snapshot group."""

    rules: list[SnapshotGroupRule]

    def validate(self, item: SnapshotGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_group_validator() -> SnapshotGroupValidator:
    return SnapshotGroupValidator(
        rules=[SnapshotGroupRowCountRangeRule(min=32, max=86400), SnapshotGroupAllowedCodeRule(allowed=["regional"]), SnapshotGroupLimitRangeRule(min=16, max=1000), SnapshotGroupNameLengthRule(max_length=32), SnapshotGroupCodePrefixRule(prefix="X")],
    )


class SnapshotGroupStore(Protocol):
    """Keeps snapshot groups by code."""

    def find(self, code: str) -> SnapshotGroup | None: ...

    def save(self, item: SnapshotGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotGroup]: ...


@dataclass
class MemorySnapshotGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotGroup]
    order: list[str]

    def find(self, code: str) -> SnapshotGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotGroup) -> None:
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

    def list(self) -> list[SnapshotGroup]:
        out: list[SnapshotGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_group_store() -> SnapshotGroupStore:
    return MemorySnapshotGroupStore(items={}, order=[])


@dataclass
class CachedSnapshotGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotGroupStore
    entries: dict[str, SnapshotGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotGroup]:
        return self.inner.list()


def new_cached_snapshot_group_store(inner: MemorySnapshotGroupStore, ttl: int, clock: Clock) -> SnapshotGroupStore:
    return CachedSnapshotGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotGroupQuery:
    """Selects snapshot groups. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotGroup]) -> list[SnapshotGroup]:
        matched: list[SnapshotGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_groups(store: SnapshotGroupStore, query: SnapshotGroupQuery) -> list[SnapshotGroup]:
    return query.apply(store.list())


@dataclass
class SnapshotGroupReport:
    """Totals of snapshot groups by name."""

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


def build_snapshot_group_report(title: str, items: list[SnapshotGroup], clock: Clock) -> SnapshotGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotGroupManager:
    """Moves snapshot groups through their life cycle and keeps a journal of what it did."""

    store: SnapshotGroupStore
    validator: SnapshotGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot group {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_snapshot_group_manager(store: SnapshotGroupStore, clock: Clock) -> SnapshotGroupManager:
    return SnapshotGroupManager(store=store, validator=default_snapshot_group_validator(), clock=clock, journal=[])


def snapshot_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_snapshot_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
