"""Rolling query cost snapshots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingQueryCostSnapshotStatus(StrEnum):
    """Where a rolling query cost snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingQueryCostSnapshot:
    """One rolling query cost snapshot, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    margin: float
    title: str
    grace_days: int
    status: RollingQueryCostSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryCostSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryCostSnapshotStatus) -> bool:
        match self.status:
            case RollingQueryCostSnapshotStatus.IDLE:
                match next_:
                    case RollingQueryCostSnapshotStatus.READY:
                        return True
                return False
            case RollingQueryCostSnapshotStatus.WARMING:
                return next_ == RollingQueryCostSnapshotStatus.DRAINING or next_ == RollingQueryCostSnapshotStatus.STOPPED
            case RollingQueryCostSnapshotStatus.READY:
                match next_:
                    case RollingQueryCostSnapshotStatus.DRAINING | RollingQueryCostSnapshotStatus.STOPPED:
                        return True
                return False
            case RollingQueryCostSnapshotStatus.DRAINING:
                match next_:
                    case RollingQueryCostSnapshotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingQueryCostSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query cost snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling query cost snapshot'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.grace_days) + float(self.ends_at), 2)

    def copy(self) -> RollingQueryCostSnapshot:
        return RollingQueryCostSnapshot(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            margin=self.margin,
            title=self.title,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_query_cost_snapshot(code: str, label: str) -> RollingQueryCostSnapshot:
    """Starts a rolling query cost snapshot in status idle."""
    return RollingQueryCostSnapshot(
        code=code,
        label=label,
        ends_at=0,
        margin=0.0,
        title="",
        grace_days=0,
        status=RollingQueryCostSnapshotStatus.IDLE,
    )


class RollingQueryCostSnapshotRule(Protocol):
    """A rule a rolling query cost snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryCostSnapshot) -> list[str]: ...


@dataclass
class RollingQueryCostSnapshotTitleLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostSnapshot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostSnapshotRequiredCodeRule:
    message: str

    def check(self, item: RollingQueryCostSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryCostSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RollingQueryCostSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryCostSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingQueryCostSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RollingQueryCostSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: RollingQueryCostSnapshot) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RollingQueryCostSnapshotValidator:
    """Runs every rule of a rolling query cost snapshot."""

    rules: list[RollingQueryCostSnapshotRule]

    def validate(self, item: RollingQueryCostSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQueryCostSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryCostSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_cost_snapshot_validator() -> RollingQueryCostSnapshotValidator:
    return RollingQueryCostSnapshotValidator(
        rules=[RollingQueryCostSnapshotTitleLengthRule(max_length=1000), RollingQueryCostSnapshotRequiredCodeRule(message="rolling query cost snapshot needs this field"), RollingQueryCostSnapshotCodeLengthRule(max_length=16), RollingQueryCostSnapshotAllowedCodeRule(allowed=[]), RollingQueryCostSnapshotMarginRangeRule(min=9.6, max=653.0)],
    )


class RollingQueryCostSnapshotStore(Protocol):
    """Keeps rolling query cost snapshots by code."""

    def find(self, code: str) -> RollingQueryCostSnapshot | None: ...

    def save(self, item: RollingQueryCostSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryCostSnapshot]: ...


@dataclass
class MemoryRollingQueryCostSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryCostSnapshot]
    order: list[str]

    def find(self, code: str) -> RollingQueryCostSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryCostSnapshot) -> None:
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

    def list(self) -> list[RollingQueryCostSnapshot]:
        out: list[RollingQueryCostSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_cost_snapshot_store() -> RollingQueryCostSnapshotStore:
    return MemoryRollingQueryCostSnapshotStore(items={}, order=[])


@dataclass
class CachedRollingQueryCostSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryCostSnapshotStore
    entries: dict[str, RollingQueryCostSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryCostSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryCostSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryCostSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryCostSnapshot]:
        return self.inner.list()


def new_cached_rolling_query_cost_snapshot_store(
    inner: MemoryRollingQueryCostSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryCostSnapshotStore:
    return CachedRollingQueryCostSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryCostSnapshotQuery:
    """Selects rolling query cost snapshots. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryCostSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryCostSnapshot]) -> list[RollingQueryCostSnapshot]:
        matched: list[RollingQueryCostSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_cost_snapshots(
    store: RollingQueryCostSnapshotStore,
    query: RollingQueryCostSnapshotQuery,
) -> list[RollingQueryCostSnapshot]:
    return query.apply(store.list())


@dataclass
class RollingQueryCostSnapshotReport:
    """Totals of rolling query cost snapshots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rolling_query_cost_snapshot_report(
    title: str,
    items: list[RollingQueryCostSnapshot],
    clock: Clock,
) -> RollingQueryCostSnapshotReport:
    groups: dict[str, list[RollingQueryCostSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingQueryCostSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RollingQueryCostSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingQueryCostSnapshotService:
    """Moves rolling query cost snapshots through their life cycle and keeps a journal of what it did."""

    store: RollingQueryCostSnapshotStore
    validator: RollingQueryCostSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQueryCostSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQueryCostSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_rolling_query_cost_snapshot_service(
    store: RollingQueryCostSnapshotStore,
    clock: Clock,
) -> RollingQueryCostSnapshotService:
    return RollingQueryCostSnapshotService(
        store=store,
        validator=default_rolling_query_cost_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def rolling_query_cost_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_rolling_query_cost_snapshot(score: float) -> str:
    """Names the band a rolling query cost snapshot score falls in."""
    if score < 46.6:
        return "low"
    if score < 66.8:
        return "critical"
    if score < 90.1:
        return "medium"
    if score < 92.6:
        return "minimal"
    return "ok"


def rolling_query_cost_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_query_cost_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54334.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54334.0:
            break
        spent += amount
        accepted += 1
    return accepted
