"""Classification adjustments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ClassificationAdjustmentStatus(StrEnum):
    """Where a classification adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ClassificationAdjustment:
    """The record of a classification adjustment and its current status."""

    code: str
    name: str
    amount: float
    starts_at: int
    priority: int
    status: ClassificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ClassificationAdjustmentStatus) -> bool:
        match self.status:
            case ClassificationAdjustmentStatus.PLANNED:
                return next_ == ClassificationAdjustmentStatus.IN_PROGRESS or next_ == ClassificationAdjustmentStatus.CANCELLED
            case ClassificationAdjustmentStatus.SCHEDULED:
                return next_ == ClassificationAdjustmentStatus.IN_PROGRESS
            case ClassificationAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case ClassificationAdjustmentStatus.CANCELLED:
                        return True
                return False
            case ClassificationAdjustmentStatus.COMPLETED:
                return next_ == ClassificationAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: ClassificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.starts_at) * self.amount, 2)

    def copy(self) -> ClassificationAdjustment:
        return ClassificationAdjustment(
            code=self.code,
            name=self.name,
            amount=self.amount,
            starts_at=self.starts_at,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_adjustment(code: str, name: str) -> ClassificationAdjustment:
    """Starts a classification adjustment in status planned."""
    return ClassificationAdjustment(
        code=code,
        name=name,
        amount=0.0,
        starts_at=0,
        priority=0,
        status=ClassificationAdjustmentStatus.PLANNED,
    )


class ClassificationAdjustmentRule(Protocol):
    """A rule a classification adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationAdjustment) -> list[str]: ...


@dataclass
class ClassificationAdjustmentPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationAdjustment) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationAdjustmentRequiredNameRule:
    message: str

    def check(self, item: ClassificationAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ClassificationAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ClassificationAdjustmentValidator:
    """Runs every rule of a classification adjustment."""

    rules: list[ClassificationAdjustmentRule]

    def validate(self, item: ClassificationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_adjustment_validator() -> ClassificationAdjustmentValidator:
    return ClassificationAdjustmentValidator(
        rules=[ClassificationAdjustmentPriorityRangeRule(min=32, max=80), ClassificationAdjustmentRequiredNameRule(message="classification adjustment needs an entry"), ClassificationAdjustmentAllowedCodeRule(allowed=["lenient", "fallback", "rolling"])],
    )


class ClassificationAdjustmentStore(Protocol):
    """Keeps classification adjustments by code."""

    def find(self, code: str) -> ClassificationAdjustment | None: ...

    def save(self, item: ClassificationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationAdjustment]: ...


@dataclass
class MemoryClassificationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationAdjustment]
    order: list[str]

    def find(self, code: str) -> ClassificationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationAdjustment) -> None:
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

    def list(self) -> list[ClassificationAdjustment]:
        out: list[ClassificationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_adjustment_store() -> ClassificationAdjustmentStore:
    return MemoryClassificationAdjustmentStore(items={}, order=[])


@dataclass
class CachedClassificationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationAdjustmentStore
    entries: dict[str, ClassificationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationAdjustment]:
        return self.inner.list()


def new_cached_classification_adjustment_store(
    inner: MemoryClassificationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ClassificationAdjustmentStore:
    return CachedClassificationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationAdjustmentQuery:
    """Selects classification adjustments. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationAdjustment]) -> list[ClassificationAdjustment]:
        matched: list[ClassificationAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_adjustments(
    store: ClassificationAdjustmentStore,
    query: ClassificationAdjustmentQuery,
) -> list[ClassificationAdjustment]:
    return query.apply(store.list())


@dataclass
class ClassificationAdjustmentView:
    """How screens and exports show a classification adjustment."""

    code: str
    name_text: str
    amount: str
    starts_at: str
    priority: str
    status_label: str


def to_classification_adjustment_view(item: ClassificationAdjustment) -> ClassificationAdjustmentView:
    return ClassificationAdjustmentView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        amount=format(item.amount, ".2f"),
        starts_at=str(item.starts_at),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_classification_adjustment_views(items: list[ClassificationAdjustment]) -> list[ClassificationAdjustmentView]:
    views: list[ClassificationAdjustmentView] = []
    for item in items:
        views.append(to_classification_adjustment_view(item))
    return views


def sum_classification_adjustment_view(view: ClassificationAdjustmentView) -> float:
    parsed_amount = float(view.amount)
    parsed_starts_at = int(view.starts_at)
    parsed_priority = int(view.priority)
    return parsed_amount + float(parsed_starts_at) + float(parsed_priority)


@dataclass
class ClassificationAdjustmentService:
    """Moves classification adjustments through their life cycle and keeps a journal of what it did."""

    store: ClassificationAdjustmentStore
    validator: ClassificationAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_adjustment_service(
    store: ClassificationAdjustmentStore,
    clock: Clock,
) -> ClassificationAdjustmentService:
    return ClassificationAdjustmentService(
        store=store,
        validator=default_classification_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def merge_classification_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_classification_adjustment(score: float) -> str:
    """Names the band a classification adjustment score falls in."""
    if score < 83.2:
        return "low"
    if score < 98.1:
        return "minimal"
    return "ok"
