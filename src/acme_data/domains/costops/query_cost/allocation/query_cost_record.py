"""Query cost records: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.notice.query_cost_notice import normalize_query_cost_notice_code
from acme_data.domains.costops.query_cost.notice.query_cost_rollup import QueryCostRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostRecordStatus(StrEnum):
    """Where a query cost record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostRecord:
    """A query cost record as the query cost team keeps it."""

    code: str
    title: str
    region: str
    score: float
    retries: int
    freshness_hours: int
    created_at: int
    row_count: int
    duration_minutes: int
    maximum: float
    bytes_scanned: int
    status: QueryCostRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostRecordStatus) -> bool:
        match self.status:
            case QueryCostRecordStatus.NEW:
                return next_ == QueryCostRecordStatus.RUNNING or next_ == QueryCostRecordStatus.DONE
            case QueryCostRecordStatus.QUEUED:
                match next_:
                    case QueryCostRecordStatus.RUNNING | QueryCostRecordStatus.DONE:
                        return True
                return False
            case QueryCostRecordStatus.RUNNING:
                match next_:
                    case QueryCostRecordStatus.DONE:
                        return True
                return False
            case QueryCostRecordStatus.DONE:
                return next_ == QueryCostRecordStatus.FAILED
        return False

    def move_to(self, next_: QueryCostRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'query cost record'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.retries), 2)

    def copy(self) -> QueryCostRecord:
        return QueryCostRecord(
            code=self.code,
            title=self.title,
            region=self.region,
            score=self.score,
            retries=self.retries,
            freshness_hours=self.freshness_hours,
            created_at=self.created_at,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_cost_record(code: str, title: str) -> QueryCostRecord:
    """Starts a query cost record in status new."""
    return QueryCostRecord(
        code=code,
        title=title,
        region="",
        score=0.0,
        retries=0,
        freshness_hours=0,
        created_at=0,
        row_count=0,
        duration_minutes=0,
        maximum=0.0,
        bytes_scanned=0,
        status=QueryCostRecordStatus.NEW,
    )


class QueryCostRecordStore(Protocol):
    """Keeps query cost records by code."""

    def find(self, code: str) -> QueryCostRecord | None: ...

    def save(self, item: QueryCostRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostRecord]: ...


@dataclass
class MemoryQueryCostRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostRecord]
    order: list[str]

    def find(self, code: str) -> QueryCostRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostRecord) -> None:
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

    def list(self) -> list[QueryCostRecord]:
        out: list[QueryCostRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_record_store() -> QueryCostRecordStore:
    return MemoryQueryCostRecordStore(items={}, order=[])


@dataclass
class CachedQueryCostRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostRecordStore
    entries: dict[str, QueryCostRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostRecord]:
        return self.inner.list()


def new_cached_query_cost_record_store(
    inner: MemoryQueryCostRecordStore,
    ttl: int,
    clock: Clock,
) -> QueryCostRecordStore:
    return CachedQueryCostRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostRecordQuery:
    """Selects query cost records. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostRecord]) -> list[QueryCostRecord]:
        matched: list[QueryCostRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_records(store: QueryCostRecordStore, query: QueryCostRecordQuery) -> list[QueryCostRecord]:
    return query.apply(store.list())


class QueryCostRecordFactor(Protocol):
    """One step of the query cost record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostRecord, value: float) -> float: ...


@dataclass
class RegionQueryCostRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: QueryCostRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryCostRecordRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: QueryCostRecord, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapQueryCostRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryCostRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostRecordEngine:
    """Runs the query cost record steps in order and keeps a trace of each."""

    steps: list[QueryCostRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostRecord) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_record_engine() -> QueryCostRecordEngine:
    return QueryCostRecordEngine(
        steps=[RegionQueryCostRecordAdjuster(factors={"online": 1.05}), RoundingQueryCostRecordAdjuster(step=0.05), QueryCostRecordRowCountOffsetAdjuster(weight=1.18), CapQueryCostRecordAdjuster(cap=26268.0), TieredQueryCostRecordAdjuster(bounds=[61.0, 4832.0], rates=[1.0, 0.85])],
        trace=[],
        floor=1.3,
        ceiling=59075.4,
    )


@dataclass
class QueryCostRecordReport:
    """Totals of query cost records by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_query_cost_record_report(title: str, items: list[QueryCostRecord], clock: Clock) -> QueryCostRecordReport:
    groups: dict[str, list[QueryCostRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return QueryCostRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_query_cost_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_cost_record(score: float) -> str:
    """Names the band a query cost record score falls in."""
    if score < 45.5:
        return "elevated"
    if score < 98.7:
        return "medium"
    return "minimal"


def query_cost_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_query_cost_rollups_for_record(items: list[QueryCostRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_query_cost_records_from_rollup(items: list[QueryCostRollup]) -> list[QueryCostRecord]:
    out: list[QueryCostRecord] = []
    for item in items:
        derived = new_query_cost_record(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_query_cost_record(item: QueryCostRecord) -> str:
    return normalize_query_cost_notice_code(item.code)
