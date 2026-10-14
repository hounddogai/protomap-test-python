"""Measure segments: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.batched_measure_budget.primary_measure_checkpoint import (
    normalize_primary_measure_checkpoint_code,
)
from acme_data.domains.semantic.measure.batched_measure_budget.rolling_measure_policy import RollingMeasurePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class MeasureSegmentStatus(StrEnum):
    """Where a measure segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureSegment:
    """A measure segment. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    discount: float
    row_count: int
    active: bool
    partition: str
    maximum: float
    duration_minutes: int
    status: MeasureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureSegmentStatus) -> bool:
        match self.status:
            case MeasureSegmentStatus.DRAFT:
                match next_:
                    case MeasureSegmentStatus.SUSPENDED:
                        return True
                return False
            case MeasureSegmentStatus.PENDING:
                return next_ == MeasureSegmentStatus.ACTIVE or next_ == MeasureSegmentStatus.SUSPENDED
            case MeasureSegmentStatus.ACTIVE:
                return next_ == MeasureSegmentStatus.SUSPENDED
            case MeasureSegmentStatus.SUSPENDED:
                match next_:
                    case MeasureSegmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(self.maximum * float(self.row_count), 2)

    def copy(self) -> MeasureSegment:
        return MeasureSegment(
            code=self.code,
            name=self.name,
            title=self.title,
            discount=self.discount,
            row_count=self.row_count,
            active=self.active,
            partition=self.partition,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_segment(code: str, name: str) -> MeasureSegment:
    """Starts a measure segment in status draft."""
    return MeasureSegment(
        code=code,
        name=name,
        title="",
        discount=0.0,
        row_count=0,
        active=False,
        partition="",
        maximum=0.0,
        duration_minutes=0,
        status=MeasureSegmentStatus.DRAFT,
    )


class MeasureSegmentRule(Protocol):
    """A rule a measure segment must pass. Check returns its problems, or none."""

    def check(self, item: MeasureSegment) -> list[str]: ...


@dataclass
class MeasureSegmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: MeasureSegment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureSegmentActiveGuardRule:
    limit: float

    def check(self, item: MeasureSegment) -> list[str]:
        if item.active and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while active"]
        return []


@dataclass
class MeasureSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: MeasureSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class MeasureSegmentNameLengthRule:
    max_length: int

    def check(self, item: MeasureSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSegmentPartitionLengthRule:
    max_length: int

    def check(self, item: MeasureSegment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureSegmentValidator:
    """Runs every rule of a measure segment."""

    rules: list[MeasureSegmentRule]

    def validate(self, item: MeasureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_segment_validator() -> MeasureSegmentValidator:
    return MeasureSegmentValidator(
        rules=[MeasureSegmentRowCountRangeRule(min=80, max=255), MeasureSegmentActiveGuardRule(limit=6.9), MeasureSegmentAllowedCodeRule(allowed=[]), MeasureSegmentNameLengthRule(max_length=1000), MeasureSegmentPartitionLengthRule(max_length=255)],
    )


class MeasureSegmentStore(Protocol):
    """Keeps measure segments by code."""

    def find(self, code: str) -> MeasureSegment | None: ...

    def save(self, item: MeasureSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureSegment]: ...


@dataclass
class MemoryMeasureSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureSegment]
    order: list[str]

    def find(self, code: str) -> MeasureSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureSegment) -> None:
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

    def list(self) -> list[MeasureSegment]:
        out: list[MeasureSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_segment_store() -> MeasureSegmentStore:
    return MemoryMeasureSegmentStore(items={}, order=[])


@dataclass
class CachedMeasureSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureSegmentStore
    entries: dict[str, MeasureSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureSegment]:
        return self.inner.list()


def new_cached_measure_segment_store(
    inner: MemoryMeasureSegmentStore,
    ttl: int,
    clock: Clock,
) -> MeasureSegmentStore:
    return CachedMeasureSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureSegmentQuery:
    """Selects measure segments. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureSegment]) -> list[MeasureSegment]:
        matched: list[MeasureSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_segments(store: MeasureSegmentStore, query: MeasureSegmentQuery) -> list[MeasureSegment]:
    return query.apply(store.list())


@dataclass
class MeasureSegmentView:
    """How screens and exports show a measure segment."""

    code: str
    name: str
    title: str
    discount_text: str
    row_count_text: str
    active: str
    partition_text: str
    maximum_text: str
    duration_minutes: str
    status_label: str


def to_measure_segment_view(item: MeasureSegment) -> MeasureSegmentView:
    return MeasureSegmentView(
        code=item.code,
        name=item.name,
        title=truncate(item.title, 64),
        discount_text=format(item.discount, ".2f"),
        row_count_text=str(item.row_count),
        active=f"{item.active}",
        partition_text=item.partition,
        maximum_text=format(item.maximum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_measure_segment_views(items: list[MeasureSegment]) -> list[MeasureSegmentView]:
    views: list[MeasureSegmentView] = []
    for item in items:
        views.append(to_measure_segment_view(item))
    return views


def sum_measure_segment_view(view: MeasureSegmentView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_row_count = int(view.row_count_text)
    parsed_maximum = float(view.maximum_text)
    return parsed_discount + float(parsed_row_count) + parsed_maximum


@dataclass
class MeasureSegmentService:
    """Moves measure segments through their life cycle and keeps a journal of what it did."""

    store: MeasureSegmentStore
    validator: MeasureSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureSegmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureSegmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_measure_segment_service(store: MeasureSegmentStore, clock: Clock) -> MeasureSegmentService:
    return MeasureSegmentService(
        store=store,
        validator=default_measure_segment_validator(),
        clock=clock,
        journal=[],
    )


def normalize_measure_segment_code(code: str) -> str:
    """Puts a measure segment code in its canonical MS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MS-"):
        return clean
    return f"MS-{clean.replace(' ', '-')}"


def merge_measure_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_measure_segment(score: float) -> str:
    """Names the band a measure segment score falls in."""
    if score < 9.5:
        return "minimal"
    if score < 47.0:
        return "low"
    if score < 67.9:
        return "elevated"
    return "watch"


def summarize_rolling_measure_policies_for_segment(items: list[RollingMeasurePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_measure_segments_from_policy(items: list[RollingMeasurePolicy]) -> list[MeasureSegment]:
    out: list[MeasureSegment] = []
    for item in items:
        derived = new_measure_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_measure_segment(item: MeasureSegment) -> str:
    return normalize_primary_measure_checkpoint_code(item.code)
