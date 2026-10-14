"""Query plan tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanTierStatus(StrEnum):
    """Where a query plan tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryPlanTier:
    """A query plan tier as the query plan team keeps it."""

    code: str
    label: str
    retries: int
    bytes_scanned: int
    ends_at: int
    model_id: str
    margin: float
    status: QueryPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanTierStatus) -> bool:
        match self.status:
            case QueryPlanTierStatus.CREATED:
                return next_ == QueryPlanTierStatus.VALIDATED or next_ == QueryPlanTierStatus.PUBLISHED
            case QueryPlanTierStatus.VALIDATED:
                match next_:
                    case QueryPlanTierStatus.RETIRED:
                        return True
                return False
            case QueryPlanTierStatus.PUBLISHED:
                match next_:
                    case QueryPlanTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'query plan tier'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.ends_at) - float(self.retries), 2)

    def copy(self) -> QueryPlanTier:
        return QueryPlanTier(
            code=self.code,
            label=self.label,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            ends_at=self.ends_at,
            model_id=self.model_id,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_tier(code: str, label: str) -> QueryPlanTier:
    """Starts a query plan tier in status created."""
    return QueryPlanTier(
        code=code,
        label=label,
        retries=0,
        bytes_scanned=0,
        ends_at=0,
        model_id="",
        margin=0.0,
        status=QueryPlanTierStatus.CREATED,
    )


class QueryPlanTierRule(Protocol):
    """A rule a query plan tier must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanTier) -> list[str]: ...


@dataclass
class QueryPlanTierMarginRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanTier) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanTierModelIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanTier) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanTierLabelLengthRule:
    max_length: int

    def check(self, item: QueryPlanTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanTierValidator:
    """Runs every rule of a query plan tier."""

    rules: list[QueryPlanTierRule]

    def validate(self, item: QueryPlanTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_tier_validator() -> QueryPlanTierValidator:
    return QueryPlanTierValidator(
        rules=[QueryPlanTierMarginRangeRule(min=0.3, max=3714.5), QueryPlanTierModelIdLengthRule(max_length=120), QueryPlanTierLabelLengthRule(max_length=1000)],
    )


class QueryPlanTierStore(Protocol):
    """Keeps query plan tiers by code."""

    def find(self, code: str) -> QueryPlanTier | None: ...

    def save(self, item: QueryPlanTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanTier]: ...


@dataclass
class MemoryQueryPlanTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanTier]
    order: list[str]

    def find(self, code: str) -> QueryPlanTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanTier) -> None:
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

    def list(self) -> list[QueryPlanTier]:
        out: list[QueryPlanTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_tier_store() -> QueryPlanTierStore:
    return MemoryQueryPlanTierStore(items={}, order=[])


@dataclass
class CachedQueryPlanTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanTierStore
    entries: dict[str, QueryPlanTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanTier]:
        return self.inner.list()


def new_cached_query_plan_tier_store(inner: MemoryQueryPlanTierStore, ttl: int, clock: Clock) -> QueryPlanTierStore:
    return CachedQueryPlanTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanTierQuery:
    """Selects query plan tiers. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanTier]) -> list[QueryPlanTier]:
        matched: list[QueryPlanTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_tiers(store: QueryPlanTierStore, query: QueryPlanTierQuery) -> list[QueryPlanTier]:
    return query.apply(store.list())


class QueryPlanTierAdjuster(Protocol):
    """One step of the query plan tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanTier, value: float) -> float: ...


@dataclass
class PercentQueryPlanTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanTierEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingQueryPlanTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQueryPlanTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryPlanTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanTierEngine:
    """Runs the query plan tier steps in order and keeps a trace of each."""

    steps: list[QueryPlanTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanTier) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[QueryPlanTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_tier_engine(flags: Registry) -> QueryPlanTierEngine:
    return QueryPlanTierEngine(
        steps=[PercentQueryPlanTierAdjuster(percent=-7.1), TieredQueryPlanTierAdjuster(bounds=[2987.0, 7627.0], rates=[0.88, 1.08]), QueryPlanTierEndsAtOffsetAdjuster(weight=0.08), RoundingQueryPlanTierAdjuster(step=0.1), FlaggedQueryPlanTierAdjuster(flags=flags, flag="query-plan-tier-seasonal", percent=-0.2), MinimumQueryPlanTierAdjuster(minimum=5.6)],
        trace=[],
        floor=4.7,
        ceiling=98358.5,
    )


@dataclass
class QueryPlanTierView:
    """How screens and exports show a query plan tier."""

    code: str
    label: str
    retries_text: str
    bytes_scanned: str
    ends_at: str
    model_id: str
    margin: str
    status_label: str


def to_query_plan_tier_view(item: QueryPlanTier) -> QueryPlanTierView:
    return QueryPlanTierView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 64),
        retries_text=str(item.retries),
        bytes_scanned=str(item.bytes_scanned),
        ends_at=str(item.ends_at),
        model_id=item.model_id,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_tier_views(items: list[QueryPlanTier]) -> list[QueryPlanTierView]:
    views: list[QueryPlanTierView] = []
    for item in items:
        views.append(to_query_plan_tier_view(item))
    return views


def sum_query_plan_tier_view(view: QueryPlanTierView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_retries) + float(parsed_bytes_scanned) + float(parsed_ends_at)


@dataclass
class QueryPlanTierReport:
    """Totals of query plan tiers by label."""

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


def build_query_plan_tier_report(title: str, items: list[QueryPlanTier], clock: Clock) -> QueryPlanTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_query_plan_tier_code(code: str) -> str:
    """Puts a query plan tier code in its canonical QPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPT-"):
        return clean
    return f"QPT-{clean.replace(' ', '-')}"


def query_plan_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def query_plan_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
