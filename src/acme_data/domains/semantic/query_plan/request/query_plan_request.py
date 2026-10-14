"""Query plan requests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryPlanRequestStatus(StrEnum):
    """Where a query plan request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QueryPlanRequest:
    """One query plan request, with what the planners need to act on it."""

    code: str
    title: str
    pinned: bool
    attributes: dict[str, str]
    ratio: float
    status: QueryPlanRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanRequestStatus) -> bool:
        match self.status:
            case QueryPlanRequestStatus.REQUESTED:
                match next_:
                    case QueryPlanRequestStatus.REVOKED:
                        return True
                return False
            case QueryPlanRequestStatus.GRANTED:
                return next_ == QueryPlanRequestStatus.REVOKED
            case QueryPlanRequestStatus.REVOKED:
                match next_:
                    case QueryPlanRequestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan request'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.ratio

    def copy(self) -> QueryPlanRequest:
        return QueryPlanRequest(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            attributes=self.attributes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_request(code: str, title: str) -> QueryPlanRequest:
    """Starts a query plan request in status requested."""
    return QueryPlanRequest(
        code=code,
        title=title,
        pinned=False,
        attributes={},
        ratio=0.0,
        status=QueryPlanRequestStatus.REQUESTED,
    )


class QueryPlanRequestRule(Protocol):
    """A rule a query plan request must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanRequest) -> list[str]: ...


@dataclass
class QueryPlanRequestRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QueryPlanRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class QueryPlanRequestCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRequestTitleLengthRule:
    max_length: int

    def check(self, item: QueryPlanRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRequestRatioRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanRequest) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanRequestRequiredTitleRule:
    message: str

    def check(self, item: QueryPlanRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanRequestValidator:
    """Runs every rule of a query plan request."""

    rules: list[QueryPlanRequestRule]

    def validate(self, item: QueryPlanRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_request_validator() -> QueryPlanRequestValidator:
    return QueryPlanRequestValidator(
        rules=[QueryPlanRequestRequiredCodeRule(message="query plan request needs an entry"), QueryPlanRequestAllowedCodeRule(allowed=["scheduled", "capped"]), QueryPlanRequestCodeLengthRule(max_length=1000), QueryPlanRequestTitleLengthRule(max_length=16), QueryPlanRequestRatioRangeRule(min=3.9, max=3224.3), QueryPlanRequestRequiredTitleRule(message="query plan request needs this field")],
    )


class QueryPlanRequestStore(Protocol):
    """Keeps query plan requests by code."""

    def find(self, code: str) -> QueryPlanRequest | None: ...

    def save(self, item: QueryPlanRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanRequest]: ...


@dataclass
class MemoryQueryPlanRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanRequest]
    order: list[str]

    def find(self, code: str) -> QueryPlanRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanRequest) -> None:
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

    def list(self) -> list[QueryPlanRequest]:
        out: list[QueryPlanRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_request_store() -> QueryPlanRequestStore:
    return MemoryQueryPlanRequestStore(items={}, order=[])


@dataclass
class CachedQueryPlanRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanRequestStore
    entries: dict[str, QueryPlanRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanRequest]:
        return self.inner.list()


def new_cached_query_plan_request_store(
    inner: MemoryQueryPlanRequestStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanRequestStore:
    return CachedQueryPlanRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanRequestQuery:
    """Selects query plan requests. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanRequest]) -> list[QueryPlanRequest]:
        matched: list[QueryPlanRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_requests(store: QueryPlanRequestStore, query: QueryPlanRequestQuery) -> list[QueryPlanRequest]:
    return query.apply(store.list())


@dataclass
class QueryPlanRequestWorkflow:
    """Moves query plan requests through their life cycle and keeps a journal of what it did."""

    store: QueryPlanRequestStore
    validator: QueryPlanRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan request {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_query_plan_request_workflow(store: QueryPlanRequestStore, clock: Clock) -> QueryPlanRequestWorkflow:
    return QueryPlanRequestWorkflow(
        store=store,
        validator=default_query_plan_request_validator(),
        clock=clock,
        journal=[],
    )


def classify_query_plan_request(score: float) -> str:
    """Names the band a query plan request score falls in."""
    if score < 42.8:
        return "elevated"
    if score < 72.0:
        return "critical"
    if score < 78.1:
        return "minimal"
    return "ok"


def probe_query_plan_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def query_plan_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
