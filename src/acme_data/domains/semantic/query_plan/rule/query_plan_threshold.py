"""Query plan thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class QueryPlanThresholdStatus(StrEnum):
    """Where a query plan threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanThreshold:
    """A query plan threshold as the query plan team keeps it."""

    code: str
    name: str
    ends_at: int
    attempts: int
    approved: bool
    ceiling: float
    score: float
    region: str
    tags: list[str]
    feature_name: str
    status: QueryPlanThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanThresholdStatus) -> bool:
        match self.status:
            case QueryPlanThresholdStatus.NEW:
                match next_:
                    case QueryPlanThresholdStatus.QUEUED | QueryPlanThresholdStatus.FAILED:
                        return True
                return False
            case QueryPlanThresholdStatus.QUEUED:
                match next_:
                    case QueryPlanThresholdStatus.RUNNING | QueryPlanThresholdStatus.FAILED:
                        return True
                return False
            case QueryPlanThresholdStatus.RUNNING:
                return next_ == QueryPlanThresholdStatus.DONE or next_ == QueryPlanThresholdStatus.FAILED
            case QueryPlanThresholdStatus.DONE:
                return next_ == QueryPlanThresholdStatus.FAILED
        return False

    def move_to(self, next_: QueryPlanThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.ends_at) - self.ceiling, 2)

    def copy(self) -> QueryPlanThreshold:
        return QueryPlanThreshold(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            attempts=self.attempts,
            approved=self.approved,
            ceiling=self.ceiling,
            score=self.score,
            region=self.region,
            tags=self.tags,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_plan_threshold(code: str, name: str) -> QueryPlanThreshold:
    """Starts a query plan threshold in status new."""
    return QueryPlanThreshold(
        code=code,
        name=name,
        ends_at=0,
        attempts=0,
        approved=False,
        ceiling=0.0,
        score=0.0,
        region="",
        tags=[],
        feature_name="",
        status=QueryPlanThresholdStatus.NEW,
    )


class QueryPlanThresholdRule(Protocol):
    """A rule a query plan threshold must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanThreshold) -> list[str]: ...


@dataclass
class QueryPlanThresholdRequiredNameRule:
    message: str

    def check(self, item: QueryPlanThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanThresholdNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanThresholdAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanThreshold) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanThresholdCeilingRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanThreshold) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanThresholdCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanThresholdValidator:
    """Runs every rule of a query plan threshold."""

    rules: list[QueryPlanThresholdRule]

    def validate(self, item: QueryPlanThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_threshold_validator() -> QueryPlanThresholdValidator:
    return QueryPlanThresholdValidator(
        rules=[QueryPlanThresholdRequiredNameRule(message="query plan threshold needs a value"), QueryPlanThresholdNameLengthRule(max_length=86400), QueryPlanThresholdAttemptsRangeRule(min=32, max=86400), QueryPlanThresholdCeilingRangeRule(min=4.7, max=4070.6), QueryPlanThresholdCodeLengthRule(max_length=86400)],
    )


class QueryPlanThresholdStore(Protocol):
    """Keeps query plan thresholds by code."""

    def find(self, code: str) -> QueryPlanThreshold | None: ...

    def save(self, item: QueryPlanThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanThreshold]: ...


@dataclass
class MemoryQueryPlanThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanThreshold]
    order: list[str]

    def find(self, code: str) -> QueryPlanThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanThreshold) -> None:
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

    def list(self) -> list[QueryPlanThreshold]:
        out: list[QueryPlanThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_threshold_store() -> QueryPlanThresholdStore:
    return MemoryQueryPlanThresholdStore(items={}, order=[])


@dataclass
class CachedQueryPlanThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanThresholdStore
    entries: dict[str, QueryPlanThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanThreshold]:
        return self.inner.list()


def new_cached_query_plan_threshold_store(
    inner: MemoryQueryPlanThresholdStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanThresholdStore:
    return CachedQueryPlanThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QueryPlanThresholdQuery:
    """Selects query plan thresholds. Empty fields match all."""

    region: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanThreshold]) -> list[QueryPlanThreshold]:
        matched: list[QueryPlanThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_thresholds(
    store: QueryPlanThresholdStore,
    query: QueryPlanThresholdQuery,
) -> list[QueryPlanThreshold]:
    return query.apply(store.list())


class QueryPlanThresholdStep(Protocol):
    """One step of the query plan threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanThreshold, value: float) -> float: ...


@dataclass
class QueryPlanThresholdAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: QueryPlanThreshold, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapQueryPlanThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryPlanThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryPlanThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanThresholdEngine:
    """Runs the query plan threshold steps in order and keeps a trace of each."""

    steps: list[QueryPlanThresholdStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanThreshold) -> float:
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

    def evaluate_all(self, items: list[QueryPlanThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_threshold_engine() -> QueryPlanThresholdEngine:
    return QueryPlanThresholdEngine(
        steps=[QueryPlanThresholdAttemptsOffsetAdjuster(weight=1.89), CapQueryPlanThresholdAdjuster(cap=30101.0), PercentQueryPlanThresholdAdjuster(percent=14.9), MinimumQueryPlanThresholdAdjuster(minimum=49.3)],
        trace=[],
        floor=3.3,
        ceiling=83467.2,
    )


@dataclass
class QueryPlanThresholdView:
    """How screens and exports show a query plan threshold."""

    code: str
    name: str
    ends_at: str
    attempts_text: str
    approved: str
    ceiling: str
    score_text: str
    region: str
    feature_name: str
    status_label: str


def to_query_plan_threshold_view(item: QueryPlanThreshold) -> QueryPlanThresholdView:
    return QueryPlanThresholdView(
        code=item.code,
        name=truncate(item.name, 80),
        ends_at=str(item.ends_at),
        attempts_text=str(item.attempts),
        approved=f"{item.approved}",
        ceiling=format(item.ceiling, ".2f"),
        score_text=format(item.score, ".2f"),
        region=item.region,
        feature_name=truncate(item.feature_name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_threshold_views(items: list[QueryPlanThreshold]) -> list[QueryPlanThresholdView]:
    views: list[QueryPlanThresholdView] = []
    for item in items:
        views.append(to_query_plan_threshold_view(item))
    return views


def sum_query_plan_threshold_view(view: QueryPlanThresholdView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_attempts = int(view.attempts_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_ends_at) + float(parsed_attempts) + parsed_ceiling


@dataclass
class QueryPlanThresholdCoordinator:
    """Moves query plan thresholds through their life cycle and keeps a journal of what it did."""

    store: QueryPlanThresholdStore
    validator: QueryPlanThresholdValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_threshold_coordinator(
    store: QueryPlanThresholdStore,
    clock: Clock,
) -> QueryPlanThresholdCoordinator:
    return QueryPlanThresholdCoordinator(
        store=store,
        validator=default_query_plan_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_threshold_engine(),
    )


def query_plan_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57509.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57509.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_query_plan_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
