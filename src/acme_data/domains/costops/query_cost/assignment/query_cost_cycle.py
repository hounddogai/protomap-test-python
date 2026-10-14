"""Query cost cycles: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.assignment.budget_assignment import (
    BudgetAssignment,
    classify_budget_assignment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostCycleStatus(StrEnum):
    """Where a query cost cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostCycle:
    """A query cost cycle as the query cost team keeps it."""

    code: str
    title: str
    duration_minutes: int
    source: str
    attempts: int
    description: str
    feature_name: str
    version: int
    status: QueryCostCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostCycleStatus) -> bool:
        match self.status:
            case QueryCostCycleStatus.NEW:
                match next_:
                    case QueryCostCycleStatus.QUEUED | QueryCostCycleStatus.DONE:
                        return True
                return False
            case QueryCostCycleStatus.QUEUED:
                return next_ == QueryCostCycleStatus.RUNNING or next_ == QueryCostCycleStatus.DONE
            case QueryCostCycleStatus.RUNNING:
                return next_ == QueryCostCycleStatus.DONE
            case QueryCostCycleStatus.DONE:
                return next_ == QueryCostCycleStatus.FAILED
        return False

    def move_to(self, next_: QueryCostCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) - float(self.duration_minutes), 2)

    def copy(self) -> QueryCostCycle:
        return QueryCostCycle(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            source=self.source,
            attempts=self.attempts,
            description=self.description,
            feature_name=self.feature_name,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_query_cost_cycle(code: str, title: str) -> QueryCostCycle:
    """Starts a query cost cycle in status new."""
    return QueryCostCycle(
        code=code,
        title=title,
        duration_minutes=0,
        source="",
        attempts=0,
        description="",
        feature_name="",
        version=0,
        status=QueryCostCycleStatus.NEW,
    )


class QueryCostCycleRule(Protocol):
    """A rule a query cost cycle must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostCycle) -> list[str]: ...


@dataclass
class QueryCostCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostCycle) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostCycleRequiredSourceRule:
    message: str

    def check(self, item: QueryCostCycle) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryCostCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class QueryCostCycleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostCycle) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostCycleVersionRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostCycle) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostCycleDescriptionLengthRule:
    max_length: int

    def check(self, item: QueryCostCycle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostCycleValidator:
    """Runs every rule of a query cost cycle."""

    rules: list[QueryCostCycleRule]

    def validate(self, item: QueryCostCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_cycle_validator() -> QueryCostCycleValidator:
    return QueryCostCycleValidator(
        rules=[QueryCostCycleDurationMinutesRangeRule(min=16, max=32), QueryCostCycleRequiredSourceRule(message="query cost cycle needs this field"), QueryCostCycleAllowedCodeRule(allowed=["capped", "global", "regional"]), QueryCostCycleAttemptsRangeRule(min=120, max=1000), QueryCostCycleVersionRangeRule(min=120, max=255), QueryCostCycleDescriptionLengthRule(max_length=255)],
    )


class QueryCostCycleStore(Protocol):
    """Keeps query cost cycles by code."""

    def find(self, code: str) -> QueryCostCycle | None: ...

    def save(self, item: QueryCostCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostCycle]: ...


@dataclass
class MemoryQueryCostCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostCycle]
    order: list[str]

    def find(self, code: str) -> QueryCostCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostCycle) -> None:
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

    def list(self) -> list[QueryCostCycle]:
        out: list[QueryCostCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_cycle_store() -> QueryCostCycleStore:
    return MemoryQueryCostCycleStore(items={}, order=[])


@dataclass
class CachedQueryCostCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostCycleStore
    entries: dict[str, QueryCostCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostCycle]:
        return self.inner.list()


def new_cached_query_cost_cycle_store(
    inner: MemoryQueryCostCycleStore,
    ttl: int,
    clock: Clock,
) -> QueryCostCycleStore:
    return CachedQueryCostCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostCycleQuery:
    """Selects query cost cycles. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostCycle]) -> list[QueryCostCycle]:
        matched: list[QueryCostCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_cycles(store: QueryCostCycleStore, query: QueryCostCycleQuery) -> list[QueryCostCycle]:
    return query.apply(store.list())


@dataclass
class QueryCostCycleView:
    """How screens and exports show a query cost cycle."""

    code: str
    title_text: str
    duration_minutes: str
    source_text: str
    attempts: str
    description: str
    feature_name: str
    version_text: str
    status_label: str


def to_query_cost_cycle_view(item: QueryCostCycle) -> QueryCostCycleView:
    return QueryCostCycleView(
        code=truncate(item.code, 40),
        title_text=item.title,
        duration_minutes=str(item.duration_minutes),
        source_text=item.source,
        attempts=str(item.attempts),
        description=item.description,
        feature_name=item.feature_name,
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_cycle_views(items: list[QueryCostCycle]) -> list[QueryCostCycleView]:
    views: list[QueryCostCycleView] = []
    for item in items:
        views.append(to_query_cost_cycle_view(item))
    return views


def sum_query_cost_cycle_view(view: QueryCostCycleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version_text)
    return float(parsed_duration_minutes) + float(parsed_attempts) + float(parsed_version)


@dataclass
class QueryCostCycleService:
    """Moves query cost cycles through their life cycle and keeps a journal of what it did."""

    store: QueryCostCycleStore
    validator: QueryCostCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostCycleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostCycleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_query_cost_cycle_service(store: QueryCostCycleStore, clock: Clock) -> QueryCostCycleService:
    return QueryCostCycleService(
        store=store,
        validator=default_query_cost_cycle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_query_cost_cycle_code(code: str) -> str:
    """Puts a query cost cycle code in its canonical QCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCC-"):
        return clean
    return f"QCC-{clean.replace(' ', '-')}"


def classify_query_cost_cycle(score: float) -> str:
    """Names the band a query cost cycle score falls in."""
    if score < 18.6:
        return "watch"
    if score < 71.6:
        return "medium"
    return "low"


def query_cost_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_query_cost_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_budget_assignments_for_cycle(items: list[BudgetAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_query_cost_cycles_from_assignment(items: list[BudgetAssignment]) -> list[QueryCostCycle]:
    out: list[QueryCostCycle] = []
    for item in items:
        derived = new_query_cost_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_query_cost_cycle(item: QueryCostCycle) -> str:
    return classify_budget_assignment(item.weighted_exposure())
