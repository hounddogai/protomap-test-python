"""Weighted query cost segments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class WeightedQueryCostSegmentStatus(StrEnum):
    """Where a weighted query cost segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedQueryCostSegment:
    """One weighted query cost segment, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    quantity: int
    expires_at: int
    segment: str
    category: str
    grace_days: int
    approved: bool
    created_at: int
    status: WeightedQueryCostSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryCostSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryCostSegmentStatus) -> bool:
        match self.status:
            case WeightedQueryCostSegmentStatus.CREATED:
                match next_:
                    case WeightedQueryCostSegmentStatus.RETIRED:
                        return True
                return False
            case WeightedQueryCostSegmentStatus.VALIDATED:
                match next_:
                    case WeightedQueryCostSegmentStatus.PUBLISHED:
                        return True
                return False
            case WeightedQueryCostSegmentStatus.PUBLISHED:
                match next_:
                    case WeightedQueryCostSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQueryCostSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query cost segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted query cost segment'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) * float(self.grace_days), 2)

    def copy(self) -> WeightedQueryCostSegment:
        return WeightedQueryCostSegment(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            quantity=self.quantity,
            expires_at=self.expires_at,
            segment=self.segment,
            category=self.category,
            grace_days=self.grace_days,
            approved=self.approved,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_query_cost_segment(code: str, name: str) -> WeightedQueryCostSegment:
    """Starts a weighted query cost segment in status created."""
    return WeightedQueryCostSegment(
        code=code,
        name=name,
        checksum="",
        quantity=0,
        expires_at=0,
        segment="",
        category="",
        grace_days=0,
        approved=False,
        created_at=0,
        status=WeightedQueryCostSegmentStatus.CREATED,
    )


class WeightedQueryCostSegmentRule(Protocol):
    """A rule a weighted query cost segment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQueryCostSegment) -> list[str]: ...


@dataclass
class WeightedQueryCostSegmentCodePrefixRule:
    prefix: str

    def check(self, item: WeightedQueryCostSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedQueryCostSegmentRequiredChecksumRule:
    message: str

    def check(self, item: WeightedQueryCostSegment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryCostSegmentCodeLengthRule:
    max_length: int

    def check(self, item: WeightedQueryCostSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQueryCostSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedQueryCostSegment) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQueryCostSegmentRequiredSegmentRule:
    message: str

    def check(self, item: WeightedQueryCostSegment) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQueryCostSegmentValidator:
    """Runs every rule of a weighted query cost segment."""

    rules: list[WeightedQueryCostSegmentRule]

    def validate(self, item: WeightedQueryCostSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQueryCostSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQueryCostSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_query_cost_segment_validator() -> WeightedQueryCostSegmentValidator:
    return WeightedQueryCostSegmentValidator(
        rules=[WeightedQueryCostSegmentCodePrefixRule(prefix="REF"), WeightedQueryCostSegmentRequiredChecksumRule(message="weighted query cost segment needs an entry"), WeightedQueryCostSegmentCodeLengthRule(max_length=80), WeightedQueryCostSegmentExpiresAtRangeRule(min=64, max=255), WeightedQueryCostSegmentRequiredSegmentRule(message="weighted query cost segment needs an entry")],
    )


class WeightedQueryCostSegmentStore(Protocol):
    """Keeps weighted query cost segments by code."""

    def find(self, code: str) -> WeightedQueryCostSegment | None: ...

    def save(self, item: WeightedQueryCostSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryCostSegment]: ...


@dataclass
class MemoryWeightedQueryCostSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryCostSegment]
    order: list[str]

    def find(self, code: str) -> WeightedQueryCostSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryCostSegment) -> None:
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

    def list(self) -> list[WeightedQueryCostSegment]:
        out: list[WeightedQueryCostSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_cost_segment_store() -> WeightedQueryCostSegmentStore:
    return MemoryWeightedQueryCostSegmentStore(items={}, order=[])


@dataclass
class CachedWeightedQueryCostSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryCostSegmentStore
    entries: dict[str, WeightedQueryCostSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryCostSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryCostSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryCostSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryCostSegment]:
        return self.inner.list()


def new_cached_weighted_query_cost_segment_store(
    inner: MemoryWeightedQueryCostSegmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryCostSegmentStore:
    return CachedWeightedQueryCostSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryCostSegmentQuery:
    """Selects weighted query cost segments. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryCostSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryCostSegment]) -> list[WeightedQueryCostSegment]:
        matched: list[WeightedQueryCostSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_cost_segments(
    store: WeightedQueryCostSegmentStore,
    query: WeightedQueryCostSegmentQuery,
) -> list[WeightedQueryCostSegment]:
    return query.apply(store.list())


@dataclass
class WeightedQueryCostSegmentView:
    """How screens and exports show a weighted query cost segment."""

    code: str
    name: str
    checksum: str
    quantity: str
    expires_at: str
    segment: str
    category_text: str
    grace_days: str
    approved_text: str
    created_at_text: str
    status_label: str


def to_weighted_query_cost_segment_view(item: WeightedQueryCostSegment) -> WeightedQueryCostSegmentView:
    return WeightedQueryCostSegmentView(
        code=item.code,
        name=item.name,
        checksum=truncate(item.checksum, 120),
        quantity=str(item.quantity),
        expires_at=str(item.expires_at),
        segment=truncate(item.segment, 64),
        category_text=item.category,
        grace_days=str(item.grace_days),
        approved_text=f"{item.approved}",
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_query_cost_segment_views(
    items: list[WeightedQueryCostSegment],
) -> list[WeightedQueryCostSegmentView]:
    views: list[WeightedQueryCostSegmentView] = []
    for item in items:
        views.append(to_weighted_query_cost_segment_view(item))
    return views


def sum_weighted_query_cost_segment_view(view: WeightedQueryCostSegmentView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_expires_at = int(view.expires_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_quantity) + float(parsed_expires_at) + float(parsed_grace_days)


@dataclass
class WeightedQueryCostSegmentCoordinator:
    """Moves weighted query cost segments through their life cycle and keeps a journal of what it did."""

    store: WeightedQueryCostSegmentStore
    validator: WeightedQueryCostSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted query cost segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedQueryCostSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted query cost segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedQueryCostSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_query_cost_segment_coordinator(
    store: WeightedQueryCostSegmentStore,
    clock: Clock,
) -> WeightedQueryCostSegmentCoordinator:
    return WeightedQueryCostSegmentCoordinator(
        store=store,
        validator=default_weighted_query_cost_segment_validator(),
        clock=clock,
        journal=[],
    )


def merge_weighted_query_cost_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_query_cost_segment_code(code: str) -> str:
    """Puts a weighted query cost segment code in its canonical WQCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WQCS-"):
        return clean
    return f"WQCS-{clean.replace(' ', '-')}"


def weighted_query_cost_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87824.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87824.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_query_cost_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
