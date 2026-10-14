"""Query cost allocations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryCostAllocationStatus(StrEnum):
    """Where a query cost allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostAllocation:
    """A query cost allocation as the query cost team keeps it."""

    code: str
    label: str
    notes: str
    cost: float
    amount: float
    quantity: int
    source: str
    drift: float
    status: QueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostAllocationStatus) -> bool:
        match self.status:
            case QueryCostAllocationStatus.PLANNED:
                return next_ == QueryCostAllocationStatus.IN_PROGRESS or next_ == QueryCostAllocationStatus.CANCELLED
            case QueryCostAllocationStatus.SCHEDULED:
                match next_:
                    case QueryCostAllocationStatus.CANCELLED:
                        return True
                return False
            case QueryCostAllocationStatus.IN_PROGRESS:
                match next_:
                    case QueryCostAllocationStatus.COMPLETED | QueryCostAllocationStatus.CANCELLED:
                        return True
                return False
            case QueryCostAllocationStatus.COMPLETED:
                return next_ == QueryCostAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: QueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(self.drift + self.cost, 2)

    def copy(self) -> QueryCostAllocation:
        return QueryCostAllocation(
            code=self.code,
            label=self.label,
            notes=self.notes,
            cost=self.cost,
            amount=self.amount,
            quantity=self.quantity,
            source=self.source,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_allocation(code: str, label: str) -> QueryCostAllocation:
    """Starts a query cost allocation in status planned."""
    return QueryCostAllocation(
        code=code,
        label=label,
        notes="",
        cost=0.0,
        amount=0.0,
        quantity=0,
        source="",
        drift=0.0,
        status=QueryCostAllocationStatus.PLANNED,
    )


class QueryCostAllocationRule(Protocol):
    """A rule a query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostAllocation) -> list[str]: ...


@dataclass
class QueryCostAllocationCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostAllocationDriftRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostAllocation) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class QueryCostAllocationRequiredSourceRule:
    message: str

    def check(self, item: QueryCostAllocation) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostAllocationValidator:
    """Runs every rule of a query cost allocation."""

    rules: list[QueryCostAllocationRule]

    def validate(self, item: QueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_allocation_validator() -> QueryCostAllocationValidator:
    return QueryCostAllocationValidator(
        rules=[QueryCostAllocationCodePrefixRule(prefix="REF"), QueryCostAllocationDriftRangeRule(min=2.3, max=3833.5), QueryCostAllocationRequiredSourceRule(message="query cost allocation needs an entry")],
    )


class QueryCostAllocationStore(Protocol):
    """Keeps query cost allocations by code."""

    def find(self, code: str) -> QueryCostAllocation | None: ...

    def save(self, item: QueryCostAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostAllocation]: ...


@dataclass
class MemoryQueryCostAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostAllocation]
    order: list[str]

    def find(self, code: str) -> QueryCostAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostAllocation) -> None:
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

    def list(self) -> list[QueryCostAllocation]:
        out: list[QueryCostAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_allocation_store() -> QueryCostAllocationStore:
    return MemoryQueryCostAllocationStore(items={}, order=[])


@dataclass
class CachedQueryCostAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostAllocationStore
    entries: dict[str, QueryCostAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostAllocation]:
        return self.inner.list()


def new_cached_query_cost_allocation_store(
    inner: MemoryQueryCostAllocationStore,
    ttl: int,
    clock: Clock,
) -> QueryCostAllocationStore:
    return CachedQueryCostAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryCostAllocationQuery:
    """Selects query cost allocations. Empty fields match all."""

    source: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostAllocation]) -> list[QueryCostAllocation]:
        matched: list[QueryCostAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_allocations(
    store: QueryCostAllocationStore,
    query: QueryCostAllocationQuery,
) -> list[QueryCostAllocation]:
    return query.apply(store.list())


class QueryCostAllocationFactor(Protocol):
    """One step of the query cost allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostAllocation, value: float) -> float: ...


@dataclass
class SourceQueryCostAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: QueryCostAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryCostAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapQueryCostAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryCostAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQueryCostAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryCostAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryCostAllocationCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: QueryCostAllocation, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class QueryCostAllocationEngine:
    """Runs the query cost allocation steps in order and keeps a trace of each."""

    steps: list[QueryCostAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostAllocation) -> float:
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

    def evaluate_all(self, items: list[QueryCostAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_allocation_engine() -> QueryCostAllocationEngine:
    return QueryCostAllocationEngine(
        steps=[SourceQueryCostAllocationAdjuster(factors={"online": 0.71, "retail": 0.81}), RoundingQueryCostAllocationAdjuster(step=1.0), CapQueryCostAllocationAdjuster(cap=45966.0), TieredQueryCostAllocationAdjuster(bounds=[1682.0, 3745.0, 7976.0], rates=[1.14, 0.83, 0.87]), QueryCostAllocationCostOffsetAdjuster(weight=1.88)],
        trace=[],
        floor=1.0,
        ceiling=38175.5,
    )


@dataclass
class QueryCostAllocationView:
    """How screens and exports show a query cost allocation."""

    code_text: str
    label: str
    notes: str
    cost: str
    amount: str
    quantity: str
    source_text: str
    drift: str
    status_label: str


def to_query_cost_allocation_view(item: QueryCostAllocation) -> QueryCostAllocationView:
    return QueryCostAllocationView(
        code_text=item.code,
        label=truncate(item.label, 40),
        notes=item.notes,
        cost=format(item.cost, ".2f"),
        amount=format(item.amount, ".2f"),
        quantity=str(item.quantity),
        source_text=truncate(item.source, 120),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_allocation_views(items: list[QueryCostAllocation]) -> list[QueryCostAllocationView]:
    views: list[QueryCostAllocationView] = []
    for item in items:
        views.append(to_query_cost_allocation_view(item))
    return views


def sum_query_cost_allocation_view(view: QueryCostAllocationView) -> float:
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount)
    parsed_quantity = int(view.quantity)
    return parsed_cost + parsed_amount + float(parsed_quantity)


def query_cost_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_query_cost_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_cost_allocation_code(code: str) -> str:
    """Puts a query cost allocation code in its canonical QCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCA-"):
        return clean
    return f"QCA-{clean.replace(' ', '-')}"


def query_cost_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
