"""Throttle cycles: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.claim.mapping_plan import MappingPlan
from acme_data.domains.ingestion.mapping.claim.mapping_rollup import mapping_rollup_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ThrottleCycleStatus(StrEnum):
    """Where a throttle cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ThrottleCycle:
    """A throttle cycle. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    budget: float
    timezone: str
    partition: str
    discount: float
    status: ThrottleCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ThrottleCycleStatus) -> bool:
        match self.status:
            case ThrottleCycleStatus.DRAFT:
                return next_ == ThrottleCycleStatus.PENDING or next_ == ThrottleCycleStatus.CLOSED
            case ThrottleCycleStatus.PENDING:
                match next_:
                    case ThrottleCycleStatus.ACTIVE:
                        return True
                return False
            case ThrottleCycleStatus.ACTIVE:
                match next_:
                    case ThrottleCycleStatus.SUSPENDED | ThrottleCycleStatus.CLOSED:
                        return True
                return False
            case ThrottleCycleStatus.SUSPENDED:
                return next_ == ThrottleCycleStatus.CLOSED
        return False

    def move_to(self, next_: ThrottleCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(self.budget - self.discount, 2)

    def copy(self) -> ThrottleCycle:
        return ThrottleCycle(
            code=self.code,
            label=self.label,
            segment=self.segment,
            budget=self.budget,
            timezone=self.timezone,
            partition=self.partition,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_throttle_cycle(code: str, label: str) -> ThrottleCycle:
    """Starts a throttle cycle in status draft."""
    return ThrottleCycle(
        code=code,
        label=label,
        segment="",
        budget=0.0,
        timezone="",
        partition="",
        discount=0.0,
        status=ThrottleCycleStatus.DRAFT,
    )


class ThrottleCycleRule(Protocol):
    """A rule a throttle cycle must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleCycle) -> list[str]: ...


@dataclass
class ThrottleCycleLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleCycleAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: ThrottleCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class ThrottleCycleCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleCycleTimezoneLengthRule:
    max_length: int

    def check(self, item: ThrottleCycle) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleCycleSegmentLengthRule:
    max_length: int

    def check(self, item: ThrottleCycle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleCycleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleCycle) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ThrottleCycleValidator:
    """Runs every rule of a throttle cycle."""

    rules: list[ThrottleCycleRule]

    def validate(self, item: ThrottleCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_cycle_validator() -> ThrottleCycleValidator:
    return ThrottleCycleValidator(
        rules=[ThrottleCycleLabelLengthRule(max_length=32), ThrottleCycleAllowedPartitionRule(allowed=["regional", "fallback"]), ThrottleCycleCodePrefixRule(prefix="ACM"), ThrottleCycleTimezoneLengthRule(max_length=255), ThrottleCycleSegmentLengthRule(max_length=64), ThrottleCycleDiscountRangeRule(min=1.5, max=3750.8)],
    )


class ThrottleCycleStore(Protocol):
    """Keeps throttle cycles by code."""

    def find(self, code: str) -> ThrottleCycle | None: ...

    def save(self, item: ThrottleCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleCycle]: ...


@dataclass
class MemoryThrottleCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleCycle]
    order: list[str]

    def find(self, code: str) -> ThrottleCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleCycle) -> None:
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

    def list(self) -> list[ThrottleCycle]:
        out: list[ThrottleCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_cycle_store() -> ThrottleCycleStore:
    return MemoryThrottleCycleStore(items={}, order=[])


@dataclass
class CachedThrottleCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleCycleStore
    entries: dict[str, ThrottleCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleCycle]:
        return self.inner.list()


def new_cached_throttle_cycle_store(inner: MemoryThrottleCycleStore, ttl: int, clock: Clock) -> ThrottleCycleStore:
    return CachedThrottleCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleCycleQuery:
    """Selects throttle cycles. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleCycle]) -> list[ThrottleCycle]:
        matched: list[ThrottleCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_cycles(store: ThrottleCycleStore, query: ThrottleCycleQuery) -> list[ThrottleCycle]:
    return query.apply(store.list())


class ThrottleCycleAdjuster(Protocol):
    """One step of the throttle cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleCycle, value: float) -> float: ...


@dataclass
class PercentThrottleCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentThrottleCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ThrottleCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleCycleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ThrottleCycle, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class ThrottleCycleEngine:
    """Runs the throttle cycle steps in order and keeps a trace of each."""

    steps: list[ThrottleCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleCycle) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_cycle_engine() -> ThrottleCycleEngine:
    return ThrottleCycleEngine(
        steps=[PercentThrottleCycleAdjuster(percent=-20.2), SegmentThrottleCycleAdjuster(factors={"north": 1.25}), ThrottleCycleBudgetOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=0.1,
        ceiling=43258.7,
    )


@dataclass
class ThrottleCycleView:
    """How screens and exports show a throttle cycle."""

    code: str
    label: str
    segment: str
    budget: str
    timezone: str
    partition_text: str
    discount: str
    status_label: str


def to_throttle_cycle_view(item: ThrottleCycle) -> ThrottleCycleView:
    return ThrottleCycleView(
        code=item.code,
        label=truncate(item.label, 64),
        segment=item.segment,
        budget=format(item.budget, ".2f"),
        timezone=truncate(item.timezone, 64),
        partition_text=item.partition,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_cycle_views(items: list[ThrottleCycle]) -> list[ThrottleCycleView]:
    views: list[ThrottleCycleView] = []
    for item in items:
        views.append(to_throttle_cycle_view(item))
    return views


def sum_throttle_cycle_view(view: ThrottleCycleView) -> float:
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    return parsed_budget + parsed_discount


@dataclass
class ThrottleCycleService:
    """Moves throttle cycles through their life cycle and keeps a journal of what it did."""

    store: ThrottleCycleStore
    validator: ThrottleCycleValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleCycleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleCycleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle cycle {code} not found")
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


def new_throttle_cycle_service(store: ThrottleCycleStore, clock: Clock) -> ThrottleCycleService:
    return ThrottleCycleService(
        store=store,
        validator=default_throttle_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_cycle_engine(),
    )


def probe_throttle_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78483.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78483.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_throttle_cycle(score: float) -> str:
    """Names the band a throttle cycle score falls in."""
    if score < 18.6:
        return "medium"
    if score < 42.8:
        return "high"
    if score < 57.1:
        return "critical"
    if score < 74.0:
        return "low"
    return "elevated"


def summarize_mapping_plans_for_cycle(items: list[MappingPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_throttle_cycles_from_plan(items: list[MappingPlan]) -> list[ThrottleCycle]:
    out: list[ThrottleCycle] = []
    for item in items:
        derived = new_throttle_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_throttle_cycle(item: ThrottleCycle) -> float:
    return mapping_rollup_weight(6, True)
