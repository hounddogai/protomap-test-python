"""Batched query plan snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedQueryPlanSnapshotStatus(StrEnum):
    """Where a batched query plan snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedQueryPlanSnapshot:
    """The record of a batched query plan snapshot and its current status."""

    code: str
    name: str
    approved: bool
    minimum: float
    dataset_id: str
    rate: float
    status: BatchedQueryPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryPlanSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryPlanSnapshotStatus) -> bool:
        match self.status:
            case BatchedQueryPlanSnapshotStatus.PLANNED:
                match next_:
                    case BatchedQueryPlanSnapshotStatus.SCHEDULED:
                        return True
                return False
            case BatchedQueryPlanSnapshotStatus.SCHEDULED:
                match next_:
                    case BatchedQueryPlanSnapshotStatus.CANCELLED:
                        return True
                return False
            case BatchedQueryPlanSnapshotStatus.IN_PROGRESS:
                match next_:
                    case BatchedQueryPlanSnapshotStatus.COMPLETED | BatchedQueryPlanSnapshotStatus.CANCELLED:
                        return True
                return False
            case BatchedQueryPlanSnapshotStatus.COMPLETED:
                return next_ == BatchedQueryPlanSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedQueryPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(self.rate + self.minimum, 2)

    def copy(self) -> BatchedQueryPlanSnapshot:
        return BatchedQueryPlanSnapshot(
            code=self.code,
            name=self.name,
            approved=self.approved,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_query_plan_snapshot(code: str, name: str) -> BatchedQueryPlanSnapshot:
    """Starts a batched query plan snapshot in status planned."""
    return BatchedQueryPlanSnapshot(
        code=code,
        name=name,
        approved=False,
        minimum=0.0,
        dataset_id="",
        rate=0.0,
        status=BatchedQueryPlanSnapshotStatus.PLANNED,
    )


class BatchedQueryPlanSnapshotRule(Protocol):
    """A rule a batched query plan snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]: ...


@dataclass
class BatchedQueryPlanSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQueryPlanSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class BatchedQueryPlanSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQueryPlanSnapshotApprovedGuardRule:
    limit: float

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        if item.approved and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while approved"]
        return []


@dataclass
class BatchedQueryPlanSnapshotRequiredCodeRule:
    message: str

    def check(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQueryPlanSnapshotValidator:
    """Runs every rule of a batched query plan snapshot."""

    rules: list[BatchedQueryPlanSnapshotRule]

    def validate(self, item: BatchedQueryPlanSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedQueryPlanSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQueryPlanSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_query_plan_snapshot_validator() -> BatchedQueryPlanSnapshotValidator:
    return BatchedQueryPlanSnapshotValidator(
        rules=[BatchedQueryPlanSnapshotCodeLengthRule(max_length=3600), BatchedQueryPlanSnapshotAllowedCodeRule(allowed=["weighted", "adaptive"]), BatchedQueryPlanSnapshotCodePrefixRule(prefix="OPS"), BatchedQueryPlanSnapshotApprovedGuardRule(limit=6.3), BatchedQueryPlanSnapshotRequiredCodeRule(message="batched query plan snapshot needs a value")],
    )


class BatchedQueryPlanSnapshotStore(Protocol):
    """Keeps batched query plan snapshots by code."""

    def find(self, code: str) -> BatchedQueryPlanSnapshot | None: ...

    def save(self, item: BatchedQueryPlanSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQueryPlanSnapshot]: ...


@dataclass
class MemoryBatchedQueryPlanSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQueryPlanSnapshot]
    order: list[str]

    def find(self, code: str) -> BatchedQueryPlanSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQueryPlanSnapshot) -> None:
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

    def list(self) -> list[BatchedQueryPlanSnapshot]:
        out: list[BatchedQueryPlanSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_query_plan_snapshot_store() -> BatchedQueryPlanSnapshotStore:
    return MemoryBatchedQueryPlanSnapshotStore(items={}, order=[])


@dataclass
class CachedBatchedQueryPlanSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQueryPlanSnapshotStore
    entries: dict[str, BatchedQueryPlanSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQueryPlanSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQueryPlanSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQueryPlanSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQueryPlanSnapshot]:
        return self.inner.list()


def new_cached_batched_query_plan_snapshot_store(
    inner: MemoryBatchedQueryPlanSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BatchedQueryPlanSnapshotStore:
    return CachedBatchedQueryPlanSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQueryPlanSnapshotQuery:
    """Selects batched query plan snapshots. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQueryPlanSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQueryPlanSnapshot]) -> list[BatchedQueryPlanSnapshot]:
        matched: list[BatchedQueryPlanSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_query_plan_snapshots(
    store: BatchedQueryPlanSnapshotStore,
    query: BatchedQueryPlanSnapshotQuery,
) -> list[BatchedQueryPlanSnapshot]:
    return query.apply(store.list())


class BatchedQueryPlanSnapshotStep(Protocol):
    """One step of the batched query plan snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float: ...


@dataclass
class FlaggedBatchedQueryPlanSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedQueryPlanSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedQueryPlanSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedQueryPlanSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedQueryPlanSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQueryPlanSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedQueryPlanSnapshotEngine:
    """Runs the batched query plan snapshot steps in order and keeps a trace of each."""

    steps: list[BatchedQueryPlanSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedQueryPlanSnapshot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedQueryPlanSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_query_plan_snapshot_engine(flags: Registry) -> BatchedQueryPlanSnapshotEngine:
    return BatchedQueryPlanSnapshotEngine(
        steps=[FlaggedBatchedQueryPlanSnapshotAdjuster(flags=flags, flag="batched-query-plan-snapshot-tiered", percent=4.3), TieredBatchedQueryPlanSnapshotAdjuster(bounds=[241.0, 997.0, 3673.0, 5570.0], rates=[1.1, 0.85, 1.05, 0.92]), MinimumBatchedQueryPlanSnapshotAdjuster(minimum=29.3), RoundingBatchedQueryPlanSnapshotAdjuster(step=0.05), CapBatchedQueryPlanSnapshotAdjuster(cap=6816.0)],
        trace=[],
        floor=1.6,
        ceiling=79213.3,
    )


@dataclass
class BatchedQueryPlanSnapshotView:
    """How screens and exports show a batched query plan snapshot."""

    code: str
    name: str
    approved_text: str
    minimum_text: str
    dataset_id: str
    rate: str
    status_label: str


def to_batched_query_plan_snapshot_view(item: BatchedQueryPlanSnapshot) -> BatchedQueryPlanSnapshotView:
    return BatchedQueryPlanSnapshotView(
        code=item.code,
        name=item.name,
        approved_text=f"{item.approved}",
        minimum_text=format(item.minimum, ".2f"),
        dataset_id=item.dataset_id,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_query_plan_snapshot_views(
    items: list[BatchedQueryPlanSnapshot],
) -> list[BatchedQueryPlanSnapshotView]:
    views: list[BatchedQueryPlanSnapshotView] = []
    for item in items:
        views.append(to_batched_query_plan_snapshot_view(item))
    return views


def sum_batched_query_plan_snapshot_view(view: BatchedQueryPlanSnapshotView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_rate = float(view.rate)
    return parsed_minimum + parsed_rate


@dataclass
class BatchedQueryPlanSnapshotReport:
    """Totals of batched query plan snapshots by name."""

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


def build_batched_query_plan_snapshot_report(
    title: str,
    items: list[BatchedQueryPlanSnapshot],
    clock: Clock,
) -> BatchedQueryPlanSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedQueryPlanSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedQueryPlanSnapshotCoordinator:
    """Moves batched query plan snapshots through their life cycle and keeps a journal of what it did."""

    store: BatchedQueryPlanSnapshotStore
    validator: BatchedQueryPlanSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: BatchedQueryPlanSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query plan snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedQueryPlanSnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query plan snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedQueryPlanSnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched query plan snapshot {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_batched_query_plan_snapshot_coordinator(
    store: BatchedQueryPlanSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> BatchedQueryPlanSnapshotCoordinator:
    return BatchedQueryPlanSnapshotCoordinator(
        store=store,
        validator=default_batched_query_plan_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_query_plan_snapshot_engine(flags),
    )


def classify_batched_query_plan_snapshot(score: float) -> str:
    """Names the band a batched query plan snapshot score falls in."""
    if score < 23.7:
        return "low"
    if score < 59.3:
        return "ok"
    if score < 93.2:
        return "critical"
    return "high"


def batched_query_plan_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68015.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68015.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_query_plan_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
