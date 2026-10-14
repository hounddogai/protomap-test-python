"""Query plan slots: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class QueryPlanSlotStatus(StrEnum):
    """Where a query plan slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanSlot:
    """One query plan slot, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    segment: str
    amount: float
    minimum: float
    status: QueryPlanSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanSlotStatus) -> bool:
        match self.status:
            case QueryPlanSlotStatus.IDLE:
                return next_ == QueryPlanSlotStatus.READY
            case QueryPlanSlotStatus.WARMING:
                return next_ == QueryPlanSlotStatus.DRAINING or next_ == QueryPlanSlotStatus.STOPPED
            case QueryPlanSlotStatus.READY:
                match next_:
                    case QueryPlanSlotStatus.DRAINING | QueryPlanSlotStatus.STOPPED:
                        return True
                return False
            case QueryPlanSlotStatus.DRAINING:
                return next_ == QueryPlanSlotStatus.STOPPED
        return False

    def move_to(self, next_: QueryPlanSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'query plan slot'} {self.code}"

    def projected_load(self) -> float:
        return round(self.amount * float(self.window_days), 2)

    def copy(self) -> QueryPlanSlot:
        return QueryPlanSlot(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            segment=self.segment,
            amount=self.amount,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_plan_slot(code: str, label: str) -> QueryPlanSlot:
    """Starts a query plan slot in status idle."""
    return QueryPlanSlot(
        code=code,
        label=label,
        window_days=0,
        segment="",
        amount=0.0,
        minimum=0.0,
        status=QueryPlanSlotStatus.IDLE,
    )


class QueryPlanSlotRule(Protocol):
    """A rule a query plan slot must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanSlot) -> list[str]: ...


@dataclass
class QueryPlanSlotCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanSlotRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanSlotAmountRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanSlot) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanSlotMinimumRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanSlot) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanSlotCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanSlotValidator:
    """Runs every rule of a query plan slot."""

    rules: list[QueryPlanSlotRule]

    def validate(self, item: QueryPlanSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_slot_validator() -> QueryPlanSlotValidator:
    return QueryPlanSlotValidator(
        rules=[QueryPlanSlotCodePrefixRule(prefix="Q"), QueryPlanSlotRequiredCodeRule(message="query plan slot needs an entry"), QueryPlanSlotAmountRangeRule(min=1.0, max=1572.8), QueryPlanSlotMinimumRangeRule(min=8.7, max=3137.1), QueryPlanSlotCodeLengthRule(max_length=1000)],
    )


class QueryPlanSlotStore(Protocol):
    """Keeps query plan slots by code."""

    def find(self, code: str) -> QueryPlanSlot | None: ...

    def save(self, item: QueryPlanSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanSlot]: ...


@dataclass
class MemoryQueryPlanSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanSlot]
    order: list[str]

    def find(self, code: str) -> QueryPlanSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanSlot) -> None:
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

    def list(self) -> list[QueryPlanSlot]:
        out: list[QueryPlanSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_slot_store() -> QueryPlanSlotStore:
    return MemoryQueryPlanSlotStore(items={}, order=[])


@dataclass
class CachedQueryPlanSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanSlotStore
    entries: dict[str, QueryPlanSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanSlot]:
        return self.inner.list()


def new_cached_query_plan_slot_store(inner: MemoryQueryPlanSlotStore, ttl: int, clock: Clock) -> QueryPlanSlotStore:
    return CachedQueryPlanSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanSlotQuery:
    """Selects query plan slots. Empty fields match all."""

    segment: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanSlot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanSlot]) -> list[QueryPlanSlot]:
        matched: list[QueryPlanSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_slots(store: QueryPlanSlotStore, query: QueryPlanSlotQuery) -> list[QueryPlanSlot]:
    return query.apply(store.list())


class QueryPlanSlotFactor(Protocol):
    """One step of the query plan slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanSlot, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentQueryPlanSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentQueryPlanSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: QueryPlanSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumQueryPlanSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanSlotEngine:
    """Runs the query plan slot steps in order and keeps a trace of each."""

    steps: list[QueryPlanSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanSlot) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[QueryPlanSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_slot_engine(flags: Registry) -> QueryPlanSlotEngine:
    return QueryPlanSlotEngine(
        steps=[FlaggedQueryPlanSlotAdjuster(flags=flags, flag="query-plan-slot-batched", percent=-1.2), TieredQueryPlanSlotAdjuster(bounds=[49.0, 2279.0], rates=[0.86, 0.87]), PercentQueryPlanSlotAdjuster(percent=3.8), SegmentQueryPlanSlotAdjuster(factors={"online": 0.83, "west": 0.79}), MinimumQueryPlanSlotAdjuster(minimum=29.0)],
        trace=[],
        floor=0.1,
        ceiling=86035.0,
    )


@dataclass
class QueryPlanSlotView:
    """How screens and exports show a query plan slot."""

    code_text: str
    label_text: str
    window_days_text: str
    segment_text: str
    amount: str
    minimum_text: str
    status_label: str


def to_query_plan_slot_view(item: QueryPlanSlot) -> QueryPlanSlotView:
    return QueryPlanSlotView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        window_days_text=str(item.window_days),
        segment_text=item.segment,
        amount=format(item.amount, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_slot_views(items: list[QueryPlanSlot]) -> list[QueryPlanSlotView]:
    views: list[QueryPlanSlotView] = []
    for item in items:
        views.append(to_query_plan_slot_view(item))
    return views


def sum_query_plan_slot_view(view: QueryPlanSlotView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_window_days) + parsed_amount + parsed_minimum


def query_plan_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_query_plan_slot_code(code: str) -> str:
    """Puts a query plan slot code in its canonical QPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPS-"):
        return clean
    return f"QPS-{clean.replace(' ', '-')}"
