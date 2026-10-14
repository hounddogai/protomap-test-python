"""View segments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ViewSegmentStatus(StrEnum):
    """Where a view segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewSegment:
    """A view segment. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    schema_version: int
    floor_value: float
    status: ViewSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewSegmentStatus) -> bool:
        match self.status:
            case ViewSegmentStatus.IDLE:
                match next_:
                    case ViewSegmentStatus.DRAINING:
                        return True
                return False
            case ViewSegmentStatus.WARMING:
                match next_:
                    case ViewSegmentStatus.STOPPED:
                        return True
                return False
            case ViewSegmentStatus.READY:
                match next_:
                    case ViewSegmentStatus.DRAINING:
                        return True
                return False
            case ViewSegmentStatus.DRAINING:
                match next_:
                    case ViewSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'view segment'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) * self.floor_value, 2)

    def copy(self) -> ViewSegment:
        return ViewSegment(
            code=self.code,
            label=self.label,
            archived=self.archived,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_view_segment(code: str, label: str) -> ViewSegment:
    """Starts a view segment in status idle."""
    return ViewSegment(
        code=code,
        label=label,
        archived=False,
        schema_version=0,
        floor_value=0.0,
        status=ViewSegmentStatus.IDLE,
    )


class ViewSegmentRule(Protocol):
    """A rule a view segment must pass. Check returns its problems, or none."""

    def check(self, item: ViewSegment) -> list[str]: ...


@dataclass
class ViewSegmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ViewSegment) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewSegmentCodePrefixRule:
    prefix: str

    def check(self, item: ViewSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewSegmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ViewSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class ViewSegmentRequiredCodeRule:
    message: str

    def check(self, item: ViewSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewSegmentRequiredLabelRule:
    message: str

    def check(self, item: ViewSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewSegmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ViewSegment) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ViewSegmentValidator:
    """Runs every rule of a view segment."""

    rules: list[ViewSegmentRule]

    def validate(self, item: ViewSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_segment_validator() -> ViewSegmentValidator:
    return ViewSegmentValidator(
        rules=[ViewSegmentSchemaVersionRangeRule(min=120, max=1000), ViewSegmentCodePrefixRule(prefix="OPS"), ViewSegmentAllowedCodeRule(allowed=["pending", "fallback"]), ViewSegmentRequiredCodeRule(message="view segment needs an entry"), ViewSegmentRequiredLabelRule(message="view segment needs an entry"), ViewSegmentFloorValueRangeRule(min=5.2, max=2546.4)],
    )


class ViewSegmentStore(Protocol):
    """Keeps view segments by code."""

    def find(self, code: str) -> ViewSegment | None: ...

    def save(self, item: ViewSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewSegment]: ...


@dataclass
class MemoryViewSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewSegment]
    order: list[str]

    def find(self, code: str) -> ViewSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewSegment) -> None:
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

    def list(self) -> list[ViewSegment]:
        out: list[ViewSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_segment_store() -> ViewSegmentStore:
    return MemoryViewSegmentStore(items={}, order=[])


@dataclass
class CachedViewSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewSegmentStore
    entries: dict[str, ViewSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewSegment]:
        return self.inner.list()


def new_cached_view_segment_store(inner: MemoryViewSegmentStore, ttl: int, clock: Clock) -> ViewSegmentStore:
    return CachedViewSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewSegmentQuery:
    """Selects view segments. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewSegment]) -> list[ViewSegment]:
        matched: list[ViewSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_segments(store: ViewSegmentStore, query: ViewSegmentQuery) -> list[ViewSegment]:
    return query.apply(store.list())


@dataclass
class ViewSegmentService:
    """Moves view segments through their life cycle and keeps a journal of what it did."""

    store: ViewSegmentStore
    validator: ViewSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_view_segment_service(store: ViewSegmentStore, clock: Clock) -> ViewSegmentService:
    return ViewSegmentService(store=store, validator=default_view_segment_validator(), clock=clock, journal=[])


def view_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_view_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84920.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84920.0:
            break
        spent += amount
        accepted += 1
    return accepted
