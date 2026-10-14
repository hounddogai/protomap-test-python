"""Query cost snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostSnapshotStatus(StrEnum):
    """Where a query cost snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryCostSnapshot:
    """One query cost snapshot, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    pinned: bool
    reviewer: str
    model_id: str
    status: QueryCostSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryCostSnapshotStatus) -> bool:
        match self.status:
            case QueryCostSnapshotStatus.OPEN:
                return next_ == QueryCostSnapshotStatus.RESOLVED
            case QueryCostSnapshotStatus.IN_REVIEW:
                return next_ == QueryCostSnapshotStatus.REOPENED
            case QueryCostSnapshotStatus.RESOLVED:
                match next_:
                    case QueryCostSnapshotStatus.ARCHIVED:
                        return True
                return False
            case QueryCostSnapshotStatus.REOPENED:
                match next_:
                    case QueryCostSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> QueryCostSnapshot:
        return QueryCostSnapshot(
            code=self.code,
            title=self.title,
            priority=self.priority,
            pinned=self.pinned,
            reviewer=self.reviewer,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_cost_snapshot(code: str, title: str) -> QueryCostSnapshot:
    """Starts a query cost snapshot in status open."""
    return QueryCostSnapshot(
        code=code,
        title=title,
        priority=0,
        pinned=False,
        reviewer="",
        model_id="",
        status=QueryCostSnapshotStatus.OPEN,
    )


class QueryCostSnapshotRule(Protocol):
    """A rule a query cost snapshot must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostSnapshot) -> list[str]: ...


@dataclass
class QueryCostSnapshotRequiredTitleRule:
    message: str

    def check(self, item: QueryCostSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostSnapshotReviewerLengthRule:
    max_length: int

    def check(self, item: QueryCostSnapshot) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostSnapshotValidator:
    """Runs every rule of a query cost snapshot."""

    rules: list[QueryCostSnapshotRule]

    def validate(self, item: QueryCostSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_snapshot_validator() -> QueryCostSnapshotValidator:
    return QueryCostSnapshotValidator(
        rules=[QueryCostSnapshotRequiredTitleRule(message="query cost snapshot needs this field"), QueryCostSnapshotCodePrefixRule(prefix="OPS"), QueryCostSnapshotReviewerLengthRule(max_length=3600)],
    )


class QueryCostSnapshotStore(Protocol):
    """Keeps query cost snapshots by code."""

    def find(self, code: str) -> QueryCostSnapshot | None: ...

    def save(self, item: QueryCostSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostSnapshot]: ...


@dataclass
class MemoryQueryCostSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostSnapshot]
    order: list[str]

    def find(self, code: str) -> QueryCostSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostSnapshot) -> None:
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

    def list(self) -> list[QueryCostSnapshot]:
        out: list[QueryCostSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_snapshot_store() -> QueryCostSnapshotStore:
    return MemoryQueryCostSnapshotStore(items={}, order=[])


@dataclass
class CachedQueryCostSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostSnapshotStore
    entries: dict[str, QueryCostSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostSnapshot]:
        return self.inner.list()


def new_cached_query_cost_snapshot_store(
    inner: MemoryQueryCostSnapshotStore,
    ttl: int,
    clock: Clock,
) -> QueryCostSnapshotStore:
    return CachedQueryCostSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostSnapshotQuery:
    """Selects query cost snapshots. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostSnapshot]) -> list[QueryCostSnapshot]:
        matched: list[QueryCostSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_snapshots(
    store: QueryCostSnapshotStore,
    query: QueryCostSnapshotQuery,
) -> list[QueryCostSnapshot]:
    return query.apply(store.list())


class QueryCostSnapshotAdjuster(Protocol):
    """One step of the query cost snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostSnapshot, value: float) -> float: ...


@dataclass
class QueryCostSnapshotPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: QueryCostSnapshot, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedQueryCostSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapQueryCostSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryCostSnapshotEngine:
    """Runs the query cost snapshot steps in order and keeps a trace of each."""

    steps: list[QueryCostSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_snapshot_engine(flags: Registry) -> QueryCostSnapshotEngine:
    return QueryCostSnapshotEngine(
        steps=[QueryCostSnapshotPriorityOffsetAdjuster(weight=1.73), FlaggedQueryCostSnapshotAdjuster(flags=flags, flag="query-cost-snapshot-rolling", percent=-9.2), CapQueryCostSnapshotAdjuster(cap=25576.0)],
        trace=[],
        floor=3.1,
        ceiling=56871.4,
    )


@dataclass
class QueryCostSnapshotView:
    """How screens and exports show a query cost snapshot."""

    code_text: str
    title: str
    priority: str
    pinned_text: str
    reviewer: str
    model_id_text: str
    status_label: str


def to_query_cost_snapshot_view(item: QueryCostSnapshot) -> QueryCostSnapshotView:
    return QueryCostSnapshotView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 120),
        priority=str(item.priority),
        pinned_text=f"{item.pinned}",
        reviewer=item.reviewer,
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_snapshot_views(items: list[QueryCostSnapshot]) -> list[QueryCostSnapshotView]:
    views: list[QueryCostSnapshotView] = []
    for item in items:
        views.append(to_query_cost_snapshot_view(item))
    return views


def sum_query_cost_snapshot_view(view: QueryCostSnapshotView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class QueryCostSnapshotReport:
    """Totals of query cost snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_query_cost_snapshot_report(
    title: str,
    items: list[QueryCostSnapshot],
    clock: Clock,
) -> QueryCostSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostSnapshotCoordinator:
    """Moves query cost snapshots through their life cycle and keeps a journal of what it did."""

    store: QueryCostSnapshotStore
    validator: QueryCostSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost snapshot {code} not found")
        result = self.engine.run(item)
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


def new_query_cost_snapshot_coordinator(
    store: QueryCostSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostSnapshotCoordinator:
    return QueryCostSnapshotCoordinator(
        store=store,
        validator=default_query_cost_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_snapshot_engine(flags),
    )


def classify_query_cost_snapshot(score: float) -> str:
    """Names the band a query cost snapshot score falls in."""
    if score < 8.7:
        return "elevated"
    if score < 8.8:
        return "low"
    if score < 9.9:
        return "high"
    if score < 56.2:
        return "medium"
    return "watch"


def query_cost_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_query_cost_snapshot_code(code: str) -> str:
    """Puts a query cost snapshot code in its canonical QCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCS-"):
        return clean
    return f"QCS-{clean.replace(' ', '-')}"


def probe_query_cost_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
