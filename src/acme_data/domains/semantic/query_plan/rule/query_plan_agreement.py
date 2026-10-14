"""Query plan agreements: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanAgreementStatus(StrEnum):
    """Where a query plan agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanAgreement:
    """A query plan agreement as the query plan team keeps it."""

    code: str
    label: str
    duration_minutes: int
    capacity: int
    attempts: int
    discount: float
    name: str
    batch_size: int
    starts_at: int
    limit: int
    checksum: str
    status: QueryPlanAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanAgreementStatus) -> bool:
        match self.status:
            case QueryPlanAgreementStatus.NEW:
                match next_:
                    case QueryPlanAgreementStatus.DONE:
                        return True
                return False
            case QueryPlanAgreementStatus.QUEUED:
                match next_:
                    case QueryPlanAgreementStatus.RUNNING:
                        return True
                return False
            case QueryPlanAgreementStatus.RUNNING:
                match next_:
                    case QueryPlanAgreementStatus.DONE | QueryPlanAgreementStatus.FAILED:
                        return True
                return False
            case QueryPlanAgreementStatus.DONE:
                return next_ == QueryPlanAgreementStatus.FAILED
        return False

    def move_to(self, next_: QueryPlanAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.discount + float(self.limit), 2)

    def copy(self) -> QueryPlanAgreement:
        return QueryPlanAgreement(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            attempts=self.attempts,
            discount=self.discount,
            name=self.name,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            limit=self.limit,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_agreement(code: str, label: str) -> QueryPlanAgreement:
    """Starts a query plan agreement in status new."""
    return QueryPlanAgreement(
        code=code,
        label=label,
        duration_minutes=0,
        capacity=0,
        attempts=0,
        discount=0.0,
        name="",
        batch_size=0,
        starts_at=0,
        limit=0,
        checksum="",
        status=QueryPlanAgreementStatus.NEW,
    )


class QueryPlanAgreementRule(Protocol):
    """A rule a query plan agreement must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanAgreement) -> list[str]: ...


@dataclass
class QueryPlanAgreementDiscountRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanAgreement) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanAgreementCapacityRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanAgreement) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanAgreementDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanAgreement) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanAgreementValidator:
    """Runs every rule of a query plan agreement."""

    rules: list[QueryPlanAgreementRule]

    def validate(self, item: QueryPlanAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_agreement_validator() -> QueryPlanAgreementValidator:
    return QueryPlanAgreementValidator(
        rules=[QueryPlanAgreementDiscountRangeRule(min=8.2, max=3558.9), QueryPlanAgreementCapacityRangeRule(min=255, max=3600), QueryPlanAgreementDurationMinutesRangeRule(min=32, max=3600)],
    )


class QueryPlanAgreementStore(Protocol):
    """Keeps query plan agreements by code."""

    def find(self, code: str) -> QueryPlanAgreement | None: ...

    def save(self, item: QueryPlanAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanAgreement]: ...


@dataclass
class MemoryQueryPlanAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanAgreement]
    order: list[str]

    def find(self, code: str) -> QueryPlanAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanAgreement) -> None:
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

    def list(self) -> list[QueryPlanAgreement]:
        out: list[QueryPlanAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_agreement_store() -> QueryPlanAgreementStore:
    return MemoryQueryPlanAgreementStore(items={}, order=[])


@dataclass
class CachedQueryPlanAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanAgreementStore
    entries: dict[str, QueryPlanAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanAgreement]:
        return self.inner.list()


def new_cached_query_plan_agreement_store(
    inner: MemoryQueryPlanAgreementStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanAgreementStore:
    return CachedQueryPlanAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryPlanAgreementQuery:
    """Selects query plan agreements. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanAgreement]) -> list[QueryPlanAgreement]:
        matched: list[QueryPlanAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_agreements(
    store: QueryPlanAgreementStore,
    query: QueryPlanAgreementQuery,
) -> list[QueryPlanAgreement]:
    return query.apply(store.list())


class QueryPlanAgreementModifier(Protocol):
    """One step of the query plan agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanAgreement, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelQueryPlanAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: QueryPlanAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapQueryPlanAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryPlanAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanAgreementEngine:
    """Runs the query plan agreement steps in order and keeps a trace of each."""

    steps: list[QueryPlanAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanAgreement) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[QueryPlanAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_agreement_engine(flags: Registry) -> QueryPlanAgreementEngine:
    return QueryPlanAgreementEngine(
        steps=[FlaggedQueryPlanAgreementAdjuster(flags=flags, flag="query-plan-agreement-strict", percent=2.6), LabelQueryPlanAgreementAdjuster(factors={"north": 0.79, "west": 1.35}), CapQueryPlanAgreementAdjuster(cap=30078.0), PercentQueryPlanAgreementAdjuster(percent=14.7), RoundingQueryPlanAgreementAdjuster(step=5.0)],
        trace=[],
        floor=1.2,
        ceiling=2369.8,
    )


@dataclass
class QueryPlanAgreementView:
    """How screens and exports show a query plan agreement."""

    code: str
    label_text: str
    duration_minutes_text: str
    capacity: str
    attempts_text: str
    discount: str
    name_text: str
    batch_size: str
    starts_at: str
    limit: str
    checksum: str
    status_label: str


def to_query_plan_agreement_view(item: QueryPlanAgreement) -> QueryPlanAgreementView:
    return QueryPlanAgreementView(
        code=item.code,
        label_text=item.label,
        duration_minutes_text=str(item.duration_minutes),
        capacity=str(item.capacity),
        attempts_text=str(item.attempts),
        discount=format(item.discount, ".2f"),
        name_text=truncate(item.name, 40),
        batch_size=str(item.batch_size),
        starts_at=str(item.starts_at),
        limit=str(item.limit),
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_agreement_views(items: list[QueryPlanAgreement]) -> list[QueryPlanAgreementView]:
    views: list[QueryPlanAgreementView] = []
    for item in items:
        views.append(to_query_plan_agreement_view(item))
    return views


def sum_query_plan_agreement_view(view: QueryPlanAgreementView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_capacity = int(view.capacity)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_duration_minutes) + float(parsed_capacity) + float(parsed_attempts)


@dataclass
class QueryPlanAgreementReport:
    """Totals of query plan agreements by label."""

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


def build_query_plan_agreement_report(
    title: str,
    items: list[QueryPlanAgreement],
    clock: Clock,
) -> QueryPlanAgreementReport:
    groups: dict[str, list[QueryPlanAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return QueryPlanAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_query_plan_agreement(score: float) -> str:
    """Names the band a query plan agreement score falls in."""
    if score < 19.1:
        return "high"
    if score < 81.7:
        return "critical"
    return "low"


def query_plan_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_query_plan_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_plan_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
