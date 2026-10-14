"""Query plan mappings: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class QueryPlanMappingStatus(StrEnum):
    """Where a query plan mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanMapping:
    """A query plan mapping as the query plan team keeps it."""

    code: str
    name: str
    null_ratio: float
    starts_at: int
    dataset_id: str
    duration_minutes: int
    limit: int
    status: QueryPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanMappingStatus) -> bool:
        match self.status:
            case QueryPlanMappingStatus.IDLE:
                return next_ == QueryPlanMappingStatus.WARMING or next_ == QueryPlanMappingStatus.READY
            case QueryPlanMappingStatus.WARMING:
                return next_ == QueryPlanMappingStatus.DRAINING
            case QueryPlanMappingStatus.READY:
                match next_:
                    case QueryPlanMappingStatus.STOPPED:
                        return True
                return False
            case QueryPlanMappingStatus.DRAINING:
                match next_:
                    case QueryPlanMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(self.null_ratio * float(self.starts_at), 2)

    def copy(self) -> QueryPlanMapping:
        return QueryPlanMapping(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            duration_minutes=self.duration_minutes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_mapping(code: str, name: str) -> QueryPlanMapping:
    """Starts a query plan mapping in status idle."""
    return QueryPlanMapping(
        code=code,
        name=name,
        null_ratio=0.0,
        starts_at=0,
        dataset_id="",
        duration_minutes=0,
        limit=0,
        status=QueryPlanMappingStatus.IDLE,
    )


class QueryPlanMappingRule(Protocol):
    """A rule a query plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanMapping) -> list[str]: ...


@dataclass
class QueryPlanMappingCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanMappingNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanMappingStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanMapping) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanMappingCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanMappingValidator:
    """Runs every rule of a query plan mapping."""

    rules: list[QueryPlanMappingRule]

    def validate(self, item: QueryPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_mapping_validator() -> QueryPlanMappingValidator:
    return QueryPlanMappingValidator(
        rules=[QueryPlanMappingCodeLengthRule(max_length=86400), QueryPlanMappingNameLengthRule(max_length=80), QueryPlanMappingStartsAtRangeRule(min=64, max=3600), QueryPlanMappingCodePrefixRule(prefix="REF")],
    )


class QueryPlanMappingStore(Protocol):
    """Keeps query plan mappings by code."""

    def find(self, code: str) -> QueryPlanMapping | None: ...

    def save(self, item: QueryPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanMapping]: ...


@dataclass
class MemoryQueryPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanMapping]
    order: list[str]

    def find(self, code: str) -> QueryPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanMapping) -> None:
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

    def list(self) -> list[QueryPlanMapping]:
        out: list[QueryPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_mapping_store() -> QueryPlanMappingStore:
    return MemoryQueryPlanMappingStore(items={}, order=[])


@dataclass
class CachedQueryPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanMappingStore
    entries: dict[str, QueryPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanMapping]:
        return self.inner.list()


def new_cached_query_plan_mapping_store(
    inner: MemoryQueryPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanMappingStore:
    return CachedQueryPlanMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanMappingQuery:
    """Selects query plan mappings. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanMapping]) -> list[QueryPlanMapping]:
        matched: list[QueryPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_mappings(store: QueryPlanMappingStore, query: QueryPlanMappingQuery) -> list[QueryPlanMapping]:
    return query.apply(store.list())


class QueryPlanMappingStep(Protocol):
    """One step of the query plan mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanMapping, value: float) -> float: ...


@dataclass
class PercentQueryPlanMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQueryPlanMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanMappingEngine:
    """Runs the query plan mapping steps in order and keeps a trace of each."""

    steps: list[QueryPlanMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanMapping) -> float:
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

    def evaluate_all(self, items: list[QueryPlanMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_mapping_engine(flags: Registry) -> QueryPlanMappingEngine:
    return QueryPlanMappingEngine(
        steps=[PercentQueryPlanMappingAdjuster(percent=7.2), RoundingQueryPlanMappingAdjuster(step=0.5), FlaggedQueryPlanMappingAdjuster(flags=flags, flag="query-plan-mapping-weighted", percent=9.0)],
        trace=[],
        floor=1.5,
        ceiling=92571.5,
    )


def query_plan_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_query_plan_mapping_code(code: str) -> str:
    """Puts a query plan mapping code in its canonical QPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPM-"):
        return clean
    return f"QPM-{clean.replace(' ', '-')}"


def query_plan_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def query_plan_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14483.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14483.0:
            break
        spent += amount
        accepted += 1
    return accepted
