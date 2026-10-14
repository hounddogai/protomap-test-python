"""Query plan variances: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanVarianceStatus(StrEnum):
    """Where a query plan variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanVariance:
    """A query plan variance as the query plan team keeps it."""

    code: str
    title: str
    cost: float
    batch_size: int
    accuracy: float
    currency: str
    description: str
    source: str
    maximum: float
    owner_team: str
    status: QueryPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanVarianceStatus) -> bool:
        match self.status:
            case QueryPlanVarianceStatus.IDLE:
                match next_:
                    case QueryPlanVarianceStatus.WARMING | QueryPlanVarianceStatus.DRAINING:
                        return True
                return False
            case QueryPlanVarianceStatus.WARMING:
                return next_ == QueryPlanVarianceStatus.READY or next_ == QueryPlanVarianceStatus.DRAINING
            case QueryPlanVarianceStatus.READY:
                match next_:
                    case QueryPlanVarianceStatus.DRAINING:
                        return True
                return False
            case QueryPlanVarianceStatus.DRAINING:
                match next_:
                    case QueryPlanVarianceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(float(self.batch_size) * self.cost, 2)

    def copy(self) -> QueryPlanVariance:
        return QueryPlanVariance(
            code=self.code,
            title=self.title,
            cost=self.cost,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            currency=self.currency,
            description=self.description,
            source=self.source,
            maximum=self.maximum,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_plan_variance(code: str, title: str) -> QueryPlanVariance:
    """Starts a query plan variance in status idle."""
    return QueryPlanVariance(
        code=code,
        title=title,
        cost=0.0,
        batch_size=0,
        accuracy=0.0,
        currency="",
        description="",
        source="",
        maximum=0.0,
        owner_team="",
        status=QueryPlanVarianceStatus.IDLE,
    )


class QueryPlanVarianceRule(Protocol):
    """A rule a query plan variance must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanVariance) -> list[str]: ...


@dataclass
class QueryPlanVarianceCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanVarianceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanVariance) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanVarianceRequiredCurrencyRule:
    message: str

    def check(self, item: QueryPlanVariance) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanVarianceCurrencyLengthRule:
    max_length: int

    def check(self, item: QueryPlanVariance) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanVarianceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanVariance) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanVarianceCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanVarianceValidator:
    """Runs every rule of a query plan variance."""

    rules: list[QueryPlanVarianceRule]

    def validate(self, item: QueryPlanVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_variance_validator() -> QueryPlanVarianceValidator:
    return QueryPlanVarianceValidator(
        rules=[QueryPlanVarianceCodeLengthRule(max_length=80), QueryPlanVarianceBatchSizeRangeRule(min=32, max=64), QueryPlanVarianceRequiredCurrencyRule(message="query plan variance needs a value"), QueryPlanVarianceCurrencyLengthRule(max_length=120), QueryPlanVarianceMaximumRangeRule(min=0.9, max=1666.0), QueryPlanVarianceCodePrefixRule(prefix="X")],
    )


class QueryPlanVarianceStore(Protocol):
    """Keeps query plan variances by code."""

    def find(self, code: str) -> QueryPlanVariance | None: ...

    def save(self, item: QueryPlanVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanVariance]: ...


@dataclass
class MemoryQueryPlanVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanVariance]
    order: list[str]

    def find(self, code: str) -> QueryPlanVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanVariance) -> None:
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

    def list(self) -> list[QueryPlanVariance]:
        out: list[QueryPlanVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_variance_store() -> QueryPlanVarianceStore:
    return MemoryQueryPlanVarianceStore(items={}, order=[])


@dataclass
class CachedQueryPlanVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanVarianceStore
    entries: dict[str, QueryPlanVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanVariance]:
        return self.inner.list()


def new_cached_query_plan_variance_store(
    inner: MemoryQueryPlanVarianceStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanVarianceStore:
    return CachedQueryPlanVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanVarianceQuery:
    """Selects query plan variances. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanVariance) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanVariance]) -> list[QueryPlanVariance]:
        matched: list[QueryPlanVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_variances(
    store: QueryPlanVarianceStore,
    query: QueryPlanVarianceQuery,
) -> list[QueryPlanVariance]:
    return query.apply(store.list())


class QueryPlanVarianceModifier(Protocol):
    """One step of the query plan variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanVariance, value: float) -> float: ...


@dataclass
class TieredQueryPlanVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceQueryPlanVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: QueryPlanVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryPlanVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanVarianceEngine:
    """Runs the query plan variance steps in order and keeps a trace of each."""

    steps: list[QueryPlanVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanVariance) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[QueryPlanVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_variance_engine() -> QueryPlanVarianceEngine:
    return QueryPlanVarianceEngine(
        steps=[TieredQueryPlanVarianceAdjuster(bounds=[322.0, 1397.0, 3197.0, 3850.0], rates=[1.0, 1.12, 0.99, 1.12]), SourceQueryPlanVarianceAdjuster(factors={"west": 0.94, "east": 1.07}), RoundingQueryPlanVarianceAdjuster(step=0.05)],
        trace=[],
        floor=3.0,
        ceiling=71462.3,
    )


@dataclass
class QueryPlanVarianceReport:
    """Totals of query plan variances by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_query_plan_variance_report(
    title: str,
    items: list[QueryPlanVariance],
    clock: Clock,
) -> QueryPlanVarianceReport:
    groups: dict[str, list[QueryPlanVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryPlanVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return QueryPlanVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_query_plan_variance(score: float) -> str:
    """Names the band a query plan variance score falls in."""
    if score < 1.1:
        return "high"
    if score < 50.3:
        return "medium"
    if score < 53.1:
        return "watch"
    if score < 84.2:
        return "low"
    return "critical"


def probe_query_plan_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
