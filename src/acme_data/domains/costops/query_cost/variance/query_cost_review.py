"""Query cost reviews: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryCostReviewStatus(StrEnum):
    """Where a query cost review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostReview:
    """The record of a query cost review and its current status."""

    code: str
    name: str
    active: bool
    freshness_hours: int
    ratio: float
    bytes_scanned: int
    weight: float
    reviewer: str
    status: QueryCostReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostReviewStatus) -> bool:
        match self.status:
            case QueryCostReviewStatus.DRAFT:
                match next_:
                    case QueryCostReviewStatus.ACTIVE | QueryCostReviewStatus.SUSPENDED:
                        return True
                return False
            case QueryCostReviewStatus.PENDING:
                return next_ == QueryCostReviewStatus.ACTIVE
            case QueryCostReviewStatus.ACTIVE:
                return next_ == QueryCostReviewStatus.SUSPENDED
            case QueryCostReviewStatus.SUSPENDED:
                match next_:
                    case QueryCostReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query cost review'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.bytes_scanned) * self.ratio, 2)

    def copy(self) -> QueryCostReview:
        return QueryCostReview(
            code=self.code,
            name=self.name,
            active=self.active,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_review(code: str, name: str) -> QueryCostReview:
    """Starts a query cost review in status draft."""
    return QueryCostReview(
        code=code,
        name=name,
        active=False,
        freshness_hours=0,
        ratio=0.0,
        bytes_scanned=0,
        weight=0.0,
        reviewer="",
        status=QueryCostReviewStatus.DRAFT,
    )


class QueryCostReviewRule(Protocol):
    """A rule a query cost review must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostReview) -> list[str]: ...


@dataclass
class QueryCostReviewRequiredNameRule:
    message: str

    def check(self, item: QueryCostReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostReviewCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostReviewActiveGuardRule:
    limit: int

    def check(self, item: QueryCostReview) -> list[str]:
        if item.active and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while active"]
        return []


@dataclass
class QueryCostReviewBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostReview) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostReviewWeightRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostReview) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostReviewReviewerLengthRule:
    max_length: int

    def check(self, item: QueryCostReview) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostReviewValidator:
    """Runs every rule of a query cost review."""

    rules: list[QueryCostReviewRule]

    def validate(self, item: QueryCostReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_review_validator() -> QueryCostReviewValidator:
    return QueryCostReviewValidator(
        rules=[QueryCostReviewRequiredNameRule(message="query cost review needs this field"), QueryCostReviewCodeLengthRule(max_length=64), QueryCostReviewActiveGuardRule(limit=255), QueryCostReviewBytesScannedRangeRule(min=255, max=1000), QueryCostReviewWeightRangeRule(min=8.8, max=889.2), QueryCostReviewReviewerLengthRule(max_length=255)],
    )


class QueryCostReviewStore(Protocol):
    """Keeps query cost reviews by code."""

    def find(self, code: str) -> QueryCostReview | None: ...

    def save(self, item: QueryCostReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostReview]: ...


@dataclass
class MemoryQueryCostReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostReview]
    order: list[str]

    def find(self, code: str) -> QueryCostReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostReview) -> None:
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

    def list(self) -> list[QueryCostReview]:
        out: list[QueryCostReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_review_store() -> QueryCostReviewStore:
    return MemoryQueryCostReviewStore(items={}, order=[])


@dataclass
class CachedQueryCostReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostReviewStore
    entries: dict[str, QueryCostReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostReview]:
        return self.inner.list()


def new_cached_query_cost_review_store(
    inner: MemoryQueryCostReviewStore,
    ttl: int,
    clock: Clock,
) -> QueryCostReviewStore:
    return CachedQueryCostReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostReviewQuery:
    """Selects query cost reviews. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostReview]) -> list[QueryCostReview]:
        matched: list[QueryCostReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_reviews(store: QueryCostReviewStore, query: QueryCostReviewQuery) -> list[QueryCostReview]:
    return query.apply(store.list())


@dataclass
class QueryCostReviewDesk:
    """Moves query cost reviews through their life cycle and keeps a journal of what it did."""

    store: QueryCostReviewStore
    validator: QueryCostReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost review {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryCostReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query cost review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryCostReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_query_cost_review_desk(store: QueryCostReviewStore, clock: Clock) -> QueryCostReviewDesk:
    return QueryCostReviewDesk(
        store=store,
        validator=default_query_cost_review_validator(),
        clock=clock,
        journal=[],
    )


def classify_query_cost_review(score: float) -> str:
    """Names the band a query cost review score falls in."""
    if score < 34.9:
        return "watch"
    if score < 44.0:
        return "minimal"
    if score < 59.3:
        return "high"
    return "low"


def probe_query_cost_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-cost-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def query_cost_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def query_cost_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
