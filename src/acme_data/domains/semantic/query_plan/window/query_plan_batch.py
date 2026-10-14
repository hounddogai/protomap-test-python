"""Query plan batches: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class QueryPlanBatchStatus(StrEnum):
    """Where a query plan batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class QueryPlanBatch:
    """The record of a query plan batch and its current status."""

    code: str
    label: str
    visible: bool
    row_count: int
    ceiling: float
    country: str
    currency: str
    limit: int
    sample_rate: float
    source: str
    margin: float
    status: QueryPlanBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanBatchStatus) -> bool:
        match self.status:
            case QueryPlanBatchStatus.IDLE:
                match next_:
                    case QueryPlanBatchStatus.WARMING | QueryPlanBatchStatus.DRAINING:
                        return True
                return False
            case QueryPlanBatchStatus.WARMING:
                match next_:
                    case QueryPlanBatchStatus.READY:
                        return True
                return False
            case QueryPlanBatchStatus.READY:
                return next_ == QueryPlanBatchStatus.DRAINING or next_ == QueryPlanBatchStatus.STOPPED
            case QueryPlanBatchStatus.DRAINING:
                match next_:
                    case QueryPlanBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(float(self.limit) - float(self.row_count), 2)

    def copy(self) -> QueryPlanBatch:
        return QueryPlanBatch(
            code=self.code,
            label=self.label,
            visible=self.visible,
            row_count=self.row_count,
            ceiling=self.ceiling,
            country=self.country,
            currency=self.currency,
            limit=self.limit,
            sample_rate=self.sample_rate,
            source=self.source,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_query_plan_batch(code: str, label: str) -> QueryPlanBatch:
    """Starts a query plan batch in status idle."""
    return QueryPlanBatch(
        code=code,
        label=label,
        visible=False,
        row_count=0,
        ceiling=0.0,
        country="",
        currency="",
        limit=0,
        sample_rate=0.0,
        source="",
        margin=0.0,
        status=QueryPlanBatchStatus.IDLE,
    )


class QueryPlanBatchRule(Protocol):
    """A rule a query plan batch must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanBatch) -> list[str]: ...


@dataclass
class QueryPlanBatchRowCountRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanBatch) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanBatchCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanBatchCountryLengthRule:
    max_length: int

    def check(self, item: QueryPlanBatch) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanBatchCeilingRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanBatch) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanBatchRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanBatchValidator:
    """Runs every rule of a query plan batch."""

    rules: list[QueryPlanBatchRule]

    def validate(self, item: QueryPlanBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_batch_validator() -> QueryPlanBatchValidator:
    return QueryPlanBatchValidator(
        rules=[QueryPlanBatchRowCountRangeRule(min=16, max=3600), QueryPlanBatchCodePrefixRule(prefix="OPS"), QueryPlanBatchCountryLengthRule(max_length=86400), QueryPlanBatchCeilingRangeRule(min=2.3, max=2531.7), QueryPlanBatchRequiredCodeRule(message="query plan batch needs this field")],
    )


class QueryPlanBatchStore(Protocol):
    """Keeps query plan batches by code."""

    def find(self, code: str) -> QueryPlanBatch | None: ...

    def save(self, item: QueryPlanBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanBatch]: ...


@dataclass
class MemoryQueryPlanBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanBatch]
    order: list[str]

    def find(self, code: str) -> QueryPlanBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanBatch) -> None:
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

    def list(self) -> list[QueryPlanBatch]:
        out: list[QueryPlanBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_batch_store() -> QueryPlanBatchStore:
    return MemoryQueryPlanBatchStore(items={}, order=[])


@dataclass
class CachedQueryPlanBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanBatchStore
    entries: dict[str, QueryPlanBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanBatch]:
        return self.inner.list()


def new_cached_query_plan_batch_store(
    inner: MemoryQueryPlanBatchStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanBatchStore:
    return CachedQueryPlanBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanBatchQuery:
    """Selects query plan batches. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanBatch]) -> list[QueryPlanBatch]:
        matched: list[QueryPlanBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_batches(store: QueryPlanBatchStore, query: QueryPlanBatchQuery) -> list[QueryPlanBatch]:
    return query.apply(store.list())


@dataclass
class QueryPlanBatchCoordinator:
    """Moves query plan batches through their life cycle and keeps a journal of what it did."""

    store: QueryPlanBatchStore
    validator: QueryPlanBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_query_plan_batch_coordinator(store: QueryPlanBatchStore, clock: Clock) -> QueryPlanBatchCoordinator:
    return QueryPlanBatchCoordinator(
        store=store,
        validator=default_query_plan_batch_validator(),
        clock=clock,
        journal=[],
    )


def normalize_query_plan_batch_code(code: str) -> str:
    """Puts a query plan batch code in its canonical QPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPB-"):
        return clean
    return f"QPB-{clean.replace(' ', '-')}"


def classify_query_plan_batch(score: float) -> str:
    """Names the band a query plan batch score falls in."""
    if score < 29.1:
        return "elevated"
    if score < 29.9:
        return "critical"
    if score < 44.8:
        return "low"
    if score < 64.1:
        return "high"
    return "ok"


def query_plan_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def query_plan_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66131.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66131.0:
            break
        spent += amount
        accepted += 1
    return accepted
