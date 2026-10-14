"""Query plan segments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class QueryPlanSegmentStatus(StrEnum):
    """Where a query plan segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryPlanSegment:
    """A query plan segment as the query plan team keeps it."""

    code: str
    label: str
    watermark: int
    ends_at: int
    attributes: dict[str, str]
    updated_at: int
    score: float
    tags: list[str]
    ceiling: float
    phone: str
    status: QueryPlanSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanSegmentStatus) -> bool:
        match self.status:
            case QueryPlanSegmentStatus.CREATED:
                return next_ == QueryPlanSegmentStatus.VALIDATED
            case QueryPlanSegmentStatus.VALIDATED:
                return next_ == QueryPlanSegmentStatus.PUBLISHED or next_ == QueryPlanSegmentStatus.RETIRED
            case QueryPlanSegmentStatus.PUBLISHED:
                match next_:
                    case QueryPlanSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.updated_at) * float(self.ends_at), 2)

    def copy(self) -> QueryPlanSegment:
        return QueryPlanSegment(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            ends_at=self.ends_at,
            attributes=self.attributes,
            updated_at=self.updated_at,
            score=self.score,
            tags=self.tags,
            ceiling=self.ceiling,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_plan_segment(code: str, label: str) -> QueryPlanSegment:
    """Starts a query plan segment in status created."""
    return QueryPlanSegment(
        code=code,
        label=label,
        watermark=0,
        ends_at=0,
        attributes={},
        updated_at=0,
        score=0.0,
        tags=[],
        ceiling=0.0,
        phone="",
        status=QueryPlanSegmentStatus.CREATED,
    )


class QueryPlanSegmentRule(Protocol):
    """A rule a query plan segment must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanSegment) -> list[str]: ...


@dataclass
class QueryPlanSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanSegment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanSegmentCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanSegmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanSegment) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanSegmentAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: QueryPlanSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is stale"]
        return []


@dataclass
class QueryPlanSegmentValidator:
    """Runs every rule of a query plan segment."""

    rules: list[QueryPlanSegmentRule]

    def validate(self, item: QueryPlanSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_segment_validator() -> QueryPlanSegmentValidator:
    return QueryPlanSegmentValidator(
        rules=[QueryPlanSegmentScoreRangeRule(min=1.5, max=4980.4), QueryPlanSegmentCodePrefixRule(prefix="ACM"), QueryPlanSegmentUpdatedAtRangeRule(min=1000, max=1000), QueryPlanSegmentAllowedPhoneRule(allowed=[])],
    )


class QueryPlanSegmentStore(Protocol):
    """Keeps query plan segments by code."""

    def find(self, code: str) -> QueryPlanSegment | None: ...

    def save(self, item: QueryPlanSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanSegment]: ...


@dataclass
class MemoryQueryPlanSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanSegment]
    order: list[str]

    def find(self, code: str) -> QueryPlanSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanSegment) -> None:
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

    def list(self) -> list[QueryPlanSegment]:
        out: list[QueryPlanSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_segment_store() -> QueryPlanSegmentStore:
    return MemoryQueryPlanSegmentStore(items={}, order=[])


@dataclass
class CachedQueryPlanSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanSegmentStore
    entries: dict[str, QueryPlanSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanSegment]:
        return self.inner.list()


def new_cached_query_plan_segment_store(
    inner: MemoryQueryPlanSegmentStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanSegmentStore:
    return CachedQueryPlanSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanSegmentQuery:
    """Selects query plan segments. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanSegment]) -> list[QueryPlanSegment]:
        matched: list[QueryPlanSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_segments(store: QueryPlanSegmentStore, query: QueryPlanSegmentQuery) -> list[QueryPlanSegment]:
    return query.apply(store.list())


@dataclass
class QueryPlanSegmentDesk:
    """Moves query plan segments through their life cycle and keeps a journal of what it did."""

    store: QueryPlanSegmentStore
    validator: QueryPlanSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_query_plan_segment_desk(store: QueryPlanSegmentStore, clock: Clock) -> QueryPlanSegmentDesk:
    return QueryPlanSegmentDesk(
        store=store,
        validator=default_query_plan_segment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_query_plan_segment_code(code: str) -> str:
    """Puts a query plan segment code in its canonical QPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPS-"):
        return clean
    return f"QPS-{clean.replace(' ', '-')}"


def merge_query_plan_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def query_plan_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
