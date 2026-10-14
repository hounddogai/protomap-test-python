"""Weighted connector snapshots: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedConnectorSnapshotStatus(StrEnum):
    """Where a weighted connector snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedConnectorSnapshot:
    """A weighted connector snapshot as the connector team keeps it."""

    code: str
    name: str
    schema_version: int
    starts_at: int
    grace_days: int
    summary: str
    status: WeightedConnectorSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConnectorSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedConnectorSnapshotStatus) -> bool:
        match self.status:
            case WeightedConnectorSnapshotStatus.DRAFT:
                return next_ == WeightedConnectorSnapshotStatus.SUSPENDED or next_ == WeightedConnectorSnapshotStatus.CLOSED
            case WeightedConnectorSnapshotStatus.PENDING:
                return next_ == WeightedConnectorSnapshotStatus.ACTIVE
            case WeightedConnectorSnapshotStatus.ACTIVE:
                return next_ == WeightedConnectorSnapshotStatus.CLOSED
            case WeightedConnectorSnapshotStatus.SUSPENDED:
                match next_:
                    case WeightedConnectorSnapshotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedConnectorSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted connector snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted connector snapshot'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.grace_days), 2)

    def copy(self) -> WeightedConnectorSnapshot:
        return WeightedConnectorSnapshot(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            starts_at=self.starts_at,
            grace_days=self.grace_days,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_connector_snapshot(code: str, name: str) -> WeightedConnectorSnapshot:
    """Starts a weighted connector snapshot in status draft."""
    return WeightedConnectorSnapshot(
        code=code,
        name=name,
        schema_version=0,
        starts_at=0,
        grace_days=0,
        summary="",
        status=WeightedConnectorSnapshotStatus.DRAFT,
    )


class WeightedConnectorSnapshotRule(Protocol):
    """A rule a weighted connector snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConnectorSnapshot) -> list[str]: ...


@dataclass
class WeightedConnectorSnapshotRequiredNameRule:
    message: str

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConnectorSnapshotGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class WeightedConnectorSnapshotNameLengthRule:
    max_length: int

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConnectorSnapshotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WeightedConnectorSnapshotRequiredCodeRule:
    message: str

    def check(self, item: WeightedConnectorSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConnectorSnapshotValidator:
    """Runs every rule of a weighted connector snapshot."""

    rules: list[WeightedConnectorSnapshotRule]

    def validate(self, item: WeightedConnectorSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedConnectorSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConnectorSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_connector_snapshot_validator() -> WeightedConnectorSnapshotValidator:
    return WeightedConnectorSnapshotValidator(
        rules=[WeightedConnectorSnapshotRequiredNameRule(message="weighted connector snapshot needs an entry"), WeightedConnectorSnapshotCodeLengthRule(max_length=80), WeightedConnectorSnapshotGraceDaysRangeRule(min=80, max=1000), WeightedConnectorSnapshotNameLengthRule(max_length=16), WeightedConnectorSnapshotStartsAtRangeRule(min=120, max=1000), WeightedConnectorSnapshotRequiredCodeRule(message="weighted connector snapshot needs a value")],
    )


class WeightedConnectorSnapshotStore(Protocol):
    """Keeps weighted connector snapshots by code."""

    def find(self, code: str) -> WeightedConnectorSnapshot | None: ...

    def save(self, item: WeightedConnectorSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConnectorSnapshot]: ...


@dataclass
class MemoryWeightedConnectorSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConnectorSnapshot]
    order: list[str]

    def find(self, code: str) -> WeightedConnectorSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConnectorSnapshot) -> None:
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

    def list(self) -> list[WeightedConnectorSnapshot]:
        out: list[WeightedConnectorSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_connector_snapshot_store() -> WeightedConnectorSnapshotStore:
    return MemoryWeightedConnectorSnapshotStore(items={}, order=[])


@dataclass
class CachedWeightedConnectorSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConnectorSnapshotStore
    entries: dict[str, WeightedConnectorSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConnectorSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConnectorSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConnectorSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConnectorSnapshot]:
        return self.inner.list()


def new_cached_weighted_connector_snapshot_store(
    inner: MemoryWeightedConnectorSnapshotStore,
    ttl: int,
    clock: Clock,
) -> WeightedConnectorSnapshotStore:
    return CachedWeightedConnectorSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConnectorSnapshotQuery:
    """Selects weighted connector snapshots. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConnectorSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConnectorSnapshot]) -> list[WeightedConnectorSnapshot]:
        matched: list[WeightedConnectorSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_connector_snapshots(
    store: WeightedConnectorSnapshotStore,
    query: WeightedConnectorSnapshotQuery,
) -> list[WeightedConnectorSnapshot]:
    return query.apply(store.list())


@dataclass
class WeightedConnectorSnapshotView:
    """How screens and exports show a weighted connector snapshot."""

    code: str
    name_text: str
    schema_version: str
    starts_at_text: str
    grace_days: str
    summary_text: str
    status_label: str


def to_weighted_connector_snapshot_view(item: WeightedConnectorSnapshot) -> WeightedConnectorSnapshotView:
    return WeightedConnectorSnapshotView(
        code=item.code,
        name_text=item.name,
        schema_version=str(item.schema_version),
        starts_at_text=str(item.starts_at),
        grace_days=str(item.grace_days),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_connector_snapshot_views(
    items: list[WeightedConnectorSnapshot],
) -> list[WeightedConnectorSnapshotView]:
    views: list[WeightedConnectorSnapshotView] = []
    for item in items:
        views.append(to_weighted_connector_snapshot_view(item))
    return views


def sum_weighted_connector_snapshot_view(view: WeightedConnectorSnapshotView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_starts_at = int(view.starts_at_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_schema_version) + float(parsed_starts_at) + float(parsed_grace_days)


@dataclass
class WeightedConnectorSnapshotReport:
    """Totals of weighted connector snapshots by name."""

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


def build_weighted_connector_snapshot_report(
    title: str,
    items: list[WeightedConnectorSnapshot],
    clock: Clock,
) -> WeightedConnectorSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConnectorSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedConnectorSnapshotWorkflow:
    """Moves weighted connector snapshots through their life cycle and keeps a journal of what it did."""

    store: WeightedConnectorSnapshotStore
    validator: WeightedConnectorSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConnectorSnapshotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted connector snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConnectorSnapshotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_weighted_connector_snapshot_workflow(
    store: WeightedConnectorSnapshotStore,
    clock: Clock,
) -> WeightedConnectorSnapshotWorkflow:
    return WeightedConnectorSnapshotWorkflow(
        store=store,
        validator=default_weighted_connector_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def weighted_connector_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_connector_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
