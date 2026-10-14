"""Query cost rollups: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostRollupStatus(StrEnum):
    """Where a query cost rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryCostRollup:
    """One query cost rollup, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    retries: int
    feature_name: str
    attributes: dict[str, str]
    null_ratio: float
    row_count: int
    ceiling: float
    status: QueryCostRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostRollupStatus) -> bool:
        match self.status:
            case QueryCostRollupStatus.CREATED:
                return next_ == QueryCostRollupStatus.PUBLISHED
            case QueryCostRollupStatus.VALIDATED:
                return next_ == QueryCostRollupStatus.PUBLISHED or next_ == QueryCostRollupStatus.RETIRED
            case QueryCostRollupStatus.PUBLISHED:
                match next_:
                    case QueryCostRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.row_count) + self.ceiling, 2)

    def copy(self) -> QueryCostRollup:
        return QueryCostRollup(
            code=self.code,
            label=self.label,
            tags=self.tags,
            retries=self.retries,
            feature_name=self.feature_name,
            attributes=self.attributes,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_cost_rollup(code: str, label: str) -> QueryCostRollup:
    """Starts a query cost rollup in status created."""
    return QueryCostRollup(
        code=code,
        label=label,
        tags=[],
        retries=0,
        feature_name="",
        attributes={},
        null_ratio=0.0,
        row_count=0,
        ceiling=0.0,
        status=QueryCostRollupStatus.CREATED,
    )


class QueryCostRollupStore(Protocol):
    """Keeps query cost rollups by code."""

    def find(self, code: str) -> QueryCostRollup | None: ...

    def save(self, item: QueryCostRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostRollup]: ...


@dataclass
class MemoryQueryCostRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostRollup]
    order: list[str]

    def find(self, code: str) -> QueryCostRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostRollup) -> None:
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

    def list(self) -> list[QueryCostRollup]:
        out: list[QueryCostRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_rollup_store() -> QueryCostRollupStore:
    return MemoryQueryCostRollupStore(items={}, order=[])


@dataclass
class CachedQueryCostRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostRollupStore
    entries: dict[str, QueryCostRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostRollup]:
        return self.inner.list()


def new_cached_query_cost_rollup_store(
    inner: MemoryQueryCostRollupStore,
    ttl: int,
    clock: Clock,
) -> QueryCostRollupStore:
    return CachedQueryCostRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostRollupQuery:
    """Selects query cost rollups. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostRollup]) -> list[QueryCostRollup]:
        matched: list[QueryCostRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_rollups(store: QueryCostRollupStore, query: QueryCostRollupQuery) -> list[QueryCostRollup]:
    return query.apply(store.list())


class QueryCostRollupFactor(Protocol):
    """One step of the query cost rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostRollup, value: float) -> float: ...


@dataclass
class CapQueryCostRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryCostRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedQueryCostRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostRollupNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: QueryCostRollup, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredQueryCostRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostRollupEngine:
    """Runs the query cost rollup steps in order and keeps a trace of each."""

    steps: list[QueryCostRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostRollup) -> float:
        current = item.effective_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_rollup_engine(flags: Registry) -> QueryCostRollupEngine:
    return QueryCostRollupEngine(
        steps=[CapQueryCostRollupAdjuster(cap=6553.0), PercentQueryCostRollupAdjuster(percent=13.5), FlaggedQueryCostRollupAdjuster(flags=flags, flag="query-cost-rollup-lenient", percent=-6.8), QueryCostRollupNullRatioOffsetAdjuster(weight=0.18), TieredQueryCostRollupAdjuster(bounds=[3484.0, 6326.0, 6505.0, 9322.0], rates=[0.87, 1.01, 1.16, 1.05])],
        trace=[],
        floor=0.8,
        ceiling=65240.7,
    )


@dataclass
class QueryCostRollupReport:
    """Totals of query cost rollups by label."""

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


def build_query_cost_rollup_report(title: str, items: list[QueryCostRollup], clock: Clock) -> QueryCostRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_query_cost_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_cost_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_query_cost_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
