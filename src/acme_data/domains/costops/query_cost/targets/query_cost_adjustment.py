"""Query cost adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostAdjustmentStatus(StrEnum):
    """Where a query cost adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryCostAdjustment:
    """A query cost adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    grace_days: int
    drift: float
    checksum: str
    title: str
    starts_at: int
    unit: str
    currency: str
    locale: str
    status: QueryCostAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostAdjustmentStatus) -> bool:
        match self.status:
            case QueryCostAdjustmentStatus.CREATED:
                match next_:
                    case QueryCostAdjustmentStatus.VALIDATED:
                        return True
                return False
            case QueryCostAdjustmentStatus.VALIDATED:
                return next_ == QueryCostAdjustmentStatus.PUBLISHED or next_ == QueryCostAdjustmentStatus.RETIRED
            case QueryCostAdjustmentStatus.PUBLISHED:
                return next_ == QueryCostAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: QueryCostAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'query cost adjustment'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.grace_days) - float(self.starts_at), 2)

    def copy(self) -> QueryCostAdjustment:
        return QueryCostAdjustment(
            code=self.code,
            name=self.name,
            archived=self.archived,
            grace_days=self.grace_days,
            drift=self.drift,
            checksum=self.checksum,
            title=self.title,
            starts_at=self.starts_at,
            unit=self.unit,
            currency=self.currency,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_query_cost_adjustment(code: str, name: str) -> QueryCostAdjustment:
    """Starts a query cost adjustment in status created."""
    return QueryCostAdjustment(
        code=code,
        name=name,
        archived=False,
        grace_days=0,
        drift=0.0,
        checksum="",
        title="",
        starts_at=0,
        unit="",
        currency="",
        locale="",
        status=QueryCostAdjustmentStatus.CREATED,
    )


class QueryCostAdjustmentRule(Protocol):
    """A rule a query cost adjustment must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostAdjustment) -> list[str]: ...


@dataclass
class QueryCostAdjustmentRequiredChecksumRule:
    message: str

    def check(self, item: QueryCostAdjustment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: QueryCostAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostAdjustmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostAdjustment) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class QueryCostAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostAdjustmentValidator:
    """Runs every rule of a query cost adjustment."""

    rules: list[QueryCostAdjustmentRule]

    def validate(self, item: QueryCostAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_adjustment_validator() -> QueryCostAdjustmentValidator:
    return QueryCostAdjustmentValidator(
        rules=[QueryCostAdjustmentRequiredChecksumRule(message="query cost adjustment needs this field"), QueryCostAdjustmentNameLengthRule(max_length=86400), QueryCostAdjustmentStartsAtRangeRule(min=32, max=1000), QueryCostAdjustmentCodePrefixRule(prefix="OPS")],
    )


class QueryCostAdjustmentStore(Protocol):
    """Keeps query cost adjustments by code."""

    def find(self, code: str) -> QueryCostAdjustment | None: ...

    def save(self, item: QueryCostAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostAdjustment]: ...


@dataclass
class MemoryQueryCostAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostAdjustment]
    order: list[str]

    def find(self, code: str) -> QueryCostAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostAdjustment) -> None:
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

    def list(self) -> list[QueryCostAdjustment]:
        out: list[QueryCostAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_adjustment_store() -> QueryCostAdjustmentStore:
    return MemoryQueryCostAdjustmentStore(items={}, order=[])


@dataclass
class CachedQueryCostAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostAdjustmentStore
    entries: dict[str, QueryCostAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostAdjustment]:
        return self.inner.list()


def new_cached_query_cost_adjustment_store(
    inner: MemoryQueryCostAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> QueryCostAdjustmentStore:
    return CachedQueryCostAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostAdjustmentQuery:
    """Selects query cost adjustments. Empty fields match all."""

    unit: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostAdjustment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostAdjustment]) -> list[QueryCostAdjustment]:
        matched: list[QueryCostAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_adjustments(
    store: QueryCostAdjustmentStore,
    query: QueryCostAdjustmentQuery,
) -> list[QueryCostAdjustment]:
    return query.apply(store.list())


class QueryCostAdjustmentAdjuster(Protocol):
    """One step of the query cost adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostAdjustment, value: float) -> float: ...


@dataclass
class QueryCostAdjustmentStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class UnitQueryCostAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQueryCostAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryCostAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedQueryCostAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentQueryCostAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryCostAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryCostAdjustmentEngine:
    """Runs the query cost adjustment steps in order and keeps a trace of each."""

    steps: list[QueryCostAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryCostAdjustment) -> float:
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

    def evaluate_all(self, items: list[QueryCostAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_cost_adjustment_engine(flags: Registry) -> QueryCostAdjustmentEngine:
    return QueryCostAdjustmentEngine(
        steps=[QueryCostAdjustmentStartsAtOffsetAdjuster(weight=1.98), UnitQueryCostAdjustmentAdjuster(factors={"central": 1.39, "east": 1.19, "online": 0.79}), CapQueryCostAdjustmentAdjuster(cap=45778.0), TieredQueryCostAdjustmentAdjuster(bounds=[1406.0, 4721.0, 9843.0], rates=[1.15, 1.05, 1.15]), FlaggedQueryCostAdjustmentAdjuster(flags=flags, flag="query-cost-adjustment-global", percent=7.3), PercentQueryCostAdjustmentAdjuster(percent=6.2)],
        trace=[],
        floor=3.0,
        ceiling=85765.0,
    )


@dataclass
class QueryCostAdjustmentView:
    """How screens and exports show a query cost adjustment."""

    code_text: str
    name: str
    archived: str
    grace_days: str
    drift_text: str
    checksum_text: str
    title: str
    starts_at: str
    unit: str
    currency: str
    locale: str
    status_label: str


def to_query_cost_adjustment_view(item: QueryCostAdjustment) -> QueryCostAdjustmentView:
    return QueryCostAdjustmentView(
        code_text=item.code,
        name=truncate(item.name, 80),
        archived=f"{item.archived}",
        grace_days=str(item.grace_days),
        drift_text=format(item.drift, ".2f"),
        checksum_text=item.checksum,
        title=item.title,
        starts_at=str(item.starts_at),
        unit=item.unit,
        currency=truncate(item.currency, 120),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_adjustment_views(items: list[QueryCostAdjustment]) -> list[QueryCostAdjustmentView]:
    views: list[QueryCostAdjustmentView] = []
    for item in items:
        views.append(to_query_cost_adjustment_view(item))
    return views


def sum_query_cost_adjustment_view(view: QueryCostAdjustmentView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_drift = float(view.drift_text)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_grace_days) + parsed_drift + float(parsed_starts_at)


@dataclass
class QueryCostAdjustmentReport:
    """Totals of query cost adjustments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_query_cost_adjustment_report(
    title: str,
    items: list[QueryCostAdjustment],
    clock: Clock,
) -> QueryCostAdjustmentReport:
    groups: dict[str, list[QueryCostAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return QueryCostAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryCostAdjustmentCoordinator:
    """Moves query cost adjustments through their life cycle and keeps a journal of what it did."""

    store: QueryCostAdjustmentStore
    validator: QueryCostAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: QueryCostAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost adjustment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_query_cost_adjustment_coordinator(
    store: QueryCostAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> QueryCostAdjustmentCoordinator:
    return QueryCostAdjustmentCoordinator(
        store=store,
        validator=default_query_cost_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_query_cost_adjustment_engine(flags),
    )


def query_cost_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_query_cost_adjustment(score: float) -> str:
    """Names the band a query cost adjustment score falls in."""
    if score < 5.2:
        return "medium"
    if score < 18.6:
        return "watch"
    return "ok"


def query_cost_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
