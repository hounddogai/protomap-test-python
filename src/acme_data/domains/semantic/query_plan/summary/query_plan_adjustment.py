"""Query plan adjustments: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryPlanAdjustmentStatus(StrEnum):
    """Where a query plan adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanAdjustment:
    """A query plan adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    external_ref: str
    discount: float
    source: str
    null_ratio: float
    rate: float
    attributes: dict[str, str]
    job_id: str
    watermark: int
    channel: str
    status: QueryPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanAdjustmentStatus) -> bool:
        match self.status:
            case QueryPlanAdjustmentStatus.REQUESTED:
                return next_ == QueryPlanAdjustmentStatus.EXPIRED
            case QueryPlanAdjustmentStatus.GRANTED:
                match next_:
                    case QueryPlanAdjustmentStatus.REVOKED | QueryPlanAdjustmentStatus.EXPIRED:
                        return True
                return False
            case QueryPlanAdjustmentStatus.REVOKED:
                match next_:
                    case QueryPlanAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan adjustment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.rate * self.null_ratio, 2)

    def copy(self) -> QueryPlanAdjustment:
        return QueryPlanAdjustment(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            discount=self.discount,
            source=self.source,
            null_ratio=self.null_ratio,
            rate=self.rate,
            attributes=self.attributes,
            job_id=self.job_id,
            watermark=self.watermark,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_plan_adjustment(code: str, title: str) -> QueryPlanAdjustment:
    """Starts a query plan adjustment in status requested."""
    return QueryPlanAdjustment(
        code=code,
        title=title,
        external_ref="",
        discount=0.0,
        source="",
        null_ratio=0.0,
        rate=0.0,
        attributes={},
        job_id="",
        watermark=0,
        channel="",
        status=QueryPlanAdjustmentStatus.REQUESTED,
    )


class QueryPlanAdjustmentRule(Protocol):
    """A rule a query plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanAdjustment) -> list[str]: ...


@dataclass
class QueryPlanAdjustmentExternalRefLengthRule:
    max_length: int

    def check(self, item: QueryPlanAdjustment) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanAdjustmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanAdjustment) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanAdjustmentValidator:
    """Runs every rule of a query plan adjustment."""

    rules: list[QueryPlanAdjustmentRule]

    def validate(self, item: QueryPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_adjustment_validator() -> QueryPlanAdjustmentValidator:
    return QueryPlanAdjustmentValidator(
        rules=[QueryPlanAdjustmentExternalRefLengthRule(max_length=3600), QueryPlanAdjustmentRequiredCodeRule(message="query plan adjustment needs a value"), QueryPlanAdjustmentDiscountRangeRule(min=0.2, max=1538.6)],
    )


class QueryPlanAdjustmentStore(Protocol):
    """Keeps query plan adjustments by code."""

    def find(self, code: str) -> QueryPlanAdjustment | None: ...

    def save(self, item: QueryPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanAdjustment]: ...


@dataclass
class MemoryQueryPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> QueryPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanAdjustment) -> None:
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

    def list(self) -> list[QueryPlanAdjustment]:
        out: list[QueryPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_adjustment_store() -> QueryPlanAdjustmentStore:
    return MemoryQueryPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedQueryPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanAdjustmentStore
    entries: dict[str, QueryPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanAdjustment]:
        return self.inner.list()


def new_cached_query_plan_adjustment_store(
    inner: MemoryQueryPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanAdjustmentStore:
    return CachedQueryPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryPlanAdjustmentQuery:
    """Selects query plan adjustments. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanAdjustment]) -> list[QueryPlanAdjustment]:
        matched: list[QueryPlanAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_adjustments(
    store: QueryPlanAdjustmentStore,
    query: QueryPlanAdjustmentQuery,
) -> list[QueryPlanAdjustment]:
    return query.apply(store.list())


class QueryPlanAdjustmentStep(Protocol):
    """One step of the query plan adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float: ...


@dataclass
class PercentQueryPlanAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapQueryPlanAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanAdjustmentDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedQueryPlanAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceQueryPlanAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: QueryPlanAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryPlanAdjustmentEngine:
    """Runs the query plan adjustment steps in order and keeps a trace of each."""

    steps: list[QueryPlanAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanAdjustment) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[QueryPlanAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_adjustment_engine(flags: Registry) -> QueryPlanAdjustmentEngine:
    return QueryPlanAdjustmentEngine(
        steps=[PercentQueryPlanAdjustmentAdjuster(percent=3.3), TieredQueryPlanAdjustmentAdjuster(bounds=[5677.0, 5806.0, 7089.0], rates=[1.04, 0.84, 1.19]), CapQueryPlanAdjustmentAdjuster(cap=1429.0), QueryPlanAdjustmentDiscountOffsetAdjuster(weight=1.9), FlaggedQueryPlanAdjustmentAdjuster(flags=flags, flag="query-plan-adjustment-rolling", percent=-7.1), SourceQueryPlanAdjustmentAdjuster(factors={"retail": 1.29, "west": 1.17, "online": 0.84})],
        trace=[],
        floor=3.7,
        ceiling=93774.7,
    )


@dataclass
class QueryPlanAdjustmentReport:
    """Totals of query plan adjustments by source."""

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


def build_query_plan_adjustment_report(
    title: str,
    items: list[QueryPlanAdjustment],
    clock: Clock,
) -> QueryPlanAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QueryPlanAdjustmentService:
    """Moves query plan adjustments through their life cycle and keeps a journal of what it did."""

    store: QueryPlanAdjustmentStore
    validator: QueryPlanAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan adjustment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_query_plan_adjustment_service(
    store: QueryPlanAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> QueryPlanAdjustmentService:
    return QueryPlanAdjustmentService(
        store=store,
        validator=default_query_plan_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_adjustment_engine(flags),
    )


def normalize_query_plan_adjustment_code(code: str) -> str:
    """Puts a query plan adjustment code in its canonical QPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPA-"):
        return clean
    return f"QPA-{clean.replace(' ', '-')}"


def classify_query_plan_adjustment(score: float) -> str:
    """Names the band a query plan adjustment score falls in."""
    if score < 23.0:
        return "watch"
    if score < 30.5:
        return "low"
    if score < 88.7:
        return "critical"
    if score < 91.9:
        return "ok"
    return "medium"
