"""Variant assignments: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class VariantAssignmentStatus(StrEnum):
    """Where a variant assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class VariantAssignment:
    """A variant assignment as the variant team keeps it."""

    code: str
    label: str
    accuracy: float
    channel: str
    duration_minutes: int
    capacity: int
    ceiling: float
    status: VariantAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: VariantAssignmentStatus) -> bool:
        match self.status:
            case VariantAssignmentStatus.DRAFT:
                return next_ == VariantAssignmentStatus.PENDING or next_ == VariantAssignmentStatus.ACTIVE
            case VariantAssignmentStatus.PENDING:
                match next_:
                    case VariantAssignmentStatus.SUSPENDED:
                        return True
                return False
            case VariantAssignmentStatus.ACTIVE:
                return next_ == VariantAssignmentStatus.SUSPENDED or next_ == VariantAssignmentStatus.CLOSED
            case VariantAssignmentStatus.SUSPENDED:
                match next_:
                    case VariantAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(float(self.capacity) - self.ceiling, 2)

    def copy(self) -> VariantAssignment:
        return VariantAssignment(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            channel=self.channel,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_assignment(code: str, label: str) -> VariantAssignment:
    """Starts a variant assignment in status draft."""
    return VariantAssignment(
        code=code,
        label=label,
        accuracy=0.0,
        channel="",
        duration_minutes=0,
        capacity=0,
        ceiling=0.0,
        status=VariantAssignmentStatus.DRAFT,
    )


class VariantAssignmentRule(Protocol):
    """A rule a variant assignment must pass. Check returns its problems, or none."""

    def check(self, item: VariantAssignment) -> list[str]: ...


@dataclass
class VariantAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: VariantAssignment) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantAssignmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: VariantAssignment) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantAssignmentRequiredCodeRule:
    message: str

    def check(self, item: VariantAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantAssignmentRequiredLabelRule:
    message: str

    def check(self, item: VariantAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: VariantAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantAssignmentValidator:
    """Runs every rule of a variant assignment."""

    rules: list[VariantAssignmentRule]

    def validate(self, item: VariantAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_assignment_validator() -> VariantAssignmentValidator:
    return VariantAssignmentValidator(
        rules=[VariantAssignmentDurationMinutesRangeRule(min=16, max=80), VariantAssignmentCeilingRangeRule(min=3.7, max=4564.7), VariantAssignmentRequiredCodeRule(message="variant assignment needs an entry"), VariantAssignmentRequiredLabelRule(message="variant assignment needs an entry"), VariantAssignmentCodeLengthRule(max_length=16)],
    )


class VariantAssignmentStore(Protocol):
    """Keeps variant assignments by code."""

    def find(self, code: str) -> VariantAssignment | None: ...

    def save(self, item: VariantAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantAssignment]: ...


@dataclass
class MemoryVariantAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantAssignment]
    order: list[str]

    def find(self, code: str) -> VariantAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantAssignment) -> None:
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

    def list(self) -> list[VariantAssignment]:
        out: list[VariantAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_assignment_store() -> VariantAssignmentStore:
    return MemoryVariantAssignmentStore(items={}, order=[])


@dataclass
class CachedVariantAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantAssignmentStore
    entries: dict[str, VariantAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantAssignment]:
        return self.inner.list()


def new_cached_variant_assignment_store(
    inner: MemoryVariantAssignmentStore,
    ttl: int,
    clock: Clock,
) -> VariantAssignmentStore:
    return CachedVariantAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantAssignmentQuery:
    """Selects variant assignments. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantAssignment]) -> list[VariantAssignment]:
        matched: list[VariantAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_assignments(
    store: VariantAssignmentStore,
    query: VariantAssignmentQuery,
) -> list[VariantAssignment]:
    return query.apply(store.list())


@dataclass
class VariantAssignmentView:
    """How screens and exports show a variant assignment."""

    code: str
    label: str
    accuracy: str
    channel_text: str
    duration_minutes_text: str
    capacity: str
    ceiling: str
    status_label: str


def to_variant_assignment_view(item: VariantAssignment) -> VariantAssignmentView:
    return VariantAssignmentView(
        code=truncate(item.code, 40),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        channel_text=truncate(item.channel, 120),
        duration_minutes_text=str(item.duration_minutes),
        capacity=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_assignment_views(items: list[VariantAssignment]) -> list[VariantAssignmentView]:
    views: list[VariantAssignmentView] = []
    for item in items:
        views.append(to_variant_assignment_view(item))
    return views


def sum_variant_assignment_view(view: VariantAssignmentView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_capacity = int(view.capacity)
    return parsed_accuracy + float(parsed_duration_minutes) + float(parsed_capacity)


def variant_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def variant_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3265.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3265.0:
            break
        spent += amount
        accepted += 1
    return accepted


def variant_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
