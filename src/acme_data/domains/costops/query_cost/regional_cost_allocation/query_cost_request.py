"""Query cost requests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QueryCostRequestStatus(StrEnum):
    """Where a query cost request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryCostRequest:
    """One query cost request, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    unit: str
    rate: float
    column: str
    weight: float
    category: str
    status: QueryCostRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryCostRequestStatus) -> bool:
        match self.status:
            case QueryCostRequestStatus.NEW:
                match next_:
                    case QueryCostRequestStatus.QUEUED | QueryCostRequestStatus.DONE:
                        return True
                return False
            case QueryCostRequestStatus.QUEUED:
                return next_ == QueryCostRequestStatus.DONE or next_ == QueryCostRequestStatus.FAILED
            case QueryCostRequestStatus.RUNNING:
                match next_:
                    case QueryCostRequestStatus.DONE | QueryCostRequestStatus.FAILED:
                        return True
                return False
            case QueryCostRequestStatus.DONE:
                return next_ == QueryCostRequestStatus.FAILED
        return False

    def move_to(self, next_: QueryCostRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.rate + self.weight, 2)

    def copy(self) -> QueryCostRequest:
        return QueryCostRequest(
            code=self.code,
            name=self.name,
            segment=self.segment,
            unit=self.unit,
            rate=self.rate,
            column=self.column,
            weight=self.weight,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_query_cost_request(code: str, name: str) -> QueryCostRequest:
    """Starts a query cost request in status new."""
    return QueryCostRequest(
        code=code,
        name=name,
        segment="",
        unit="",
        rate=0.0,
        column="",
        weight=0.0,
        category="",
        status=QueryCostRequestStatus.NEW,
    )


class QueryCostRequestRule(Protocol):
    """A rule a query cost request must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostRequest) -> list[str]: ...


@dataclass
class QueryCostRequestSegmentLengthRule:
    max_length: int

    def check(self, item: QueryCostRequest) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostRequestCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostRequestNameLengthRule:
    max_length: int

    def check(self, item: QueryCostRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostRequestWeightRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostRequest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostRequestAllowedColumnRule:
    allowed: list[str]

    def check(self, item: QueryCostRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is missing"]
        return []


@dataclass
class QueryCostRequestValidator:
    """Runs every rule of a query cost request."""

    rules: list[QueryCostRequestRule]

    def validate(self, item: QueryCostRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_request_validator() -> QueryCostRequestValidator:
    return QueryCostRequestValidator(
        rules=[QueryCostRequestSegmentLengthRule(max_length=32), QueryCostRequestCodeLengthRule(max_length=16), QueryCostRequestNameLengthRule(max_length=120), QueryCostRequestWeightRangeRule(min=4.6, max=1223.3), QueryCostRequestAllowedColumnRule(allowed=["rolling"])],
    )


class QueryCostRequestStore(Protocol):
    """Keeps query cost requests by code."""

    def find(self, code: str) -> QueryCostRequest | None: ...

    def save(self, item: QueryCostRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostRequest]: ...


@dataclass
class MemoryQueryCostRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostRequest]
    order: list[str]

    def find(self, code: str) -> QueryCostRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostRequest) -> None:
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

    def list(self) -> list[QueryCostRequest]:
        out: list[QueryCostRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_request_store() -> QueryCostRequestStore:
    return MemoryQueryCostRequestStore(items={}, order=[])


@dataclass
class CachedQueryCostRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostRequestStore
    entries: dict[str, QueryCostRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostRequest]:
        return self.inner.list()


def new_cached_query_cost_request_store(
    inner: MemoryQueryCostRequestStore,
    ttl: int,
    clock: Clock,
) -> QueryCostRequestStore:
    return CachedQueryCostRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostRequestQuery:
    """Selects query cost requests. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostRequest]) -> list[QueryCostRequest]:
        matched: list[QueryCostRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_requests(store: QueryCostRequestStore, query: QueryCostRequestQuery) -> list[QueryCostRequest]:
    return query.apply(store.list())


@dataclass
class QueryCostRequestView:
    """How screens and exports show a query cost request."""

    code: str
    name: str
    segment: str
    unit: str
    rate: str
    column: str
    weight: str
    category_text: str
    status_label: str


def to_query_cost_request_view(item: QueryCostRequest) -> QueryCostRequestView:
    return QueryCostRequestView(
        code=truncate(item.code, 64),
        name=item.name,
        segment=item.segment,
        unit=item.unit,
        rate=format(item.rate, ".2f"),
        column=truncate(item.column, 80),
        weight=format(item.weight, ".2f"),
        category_text=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_request_views(items: list[QueryCostRequest]) -> list[QueryCostRequestView]:
    views: list[QueryCostRequestView] = []
    for item in items:
        views.append(to_query_cost_request_view(item))
    return views


def sum_query_cost_request_view(view: QueryCostRequestView) -> float:
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight)
    return parsed_rate + parsed_weight


@dataclass
class QueryCostRequestDesk:
    """Moves query cost requests through their life cycle and keeps a journal of what it did."""

    store: QueryCostRequestStore
    validator: QueryCostRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost request {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostRequestStatus.FAILED)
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


def new_query_cost_request_desk(store: QueryCostRequestStore, clock: Clock) -> QueryCostRequestDesk:
    return QueryCostRequestDesk(
        store=store,
        validator=default_query_cost_request_validator(),
        clock=clock,
        journal=[],
    )


def query_cost_request_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_query_cost_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_query_cost_request(score: float) -> str:
    """Names the band a query cost request score falls in."""
    if score < 31.9:
        return "medium"
    if score < 65.4:
        return "ok"
    return "watch"


def query_cost_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
