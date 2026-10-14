"""View adjustments: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ViewAdjustmentStatus(StrEnum):
    """Where a view adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ViewAdjustment:
    """The record of a view adjustment and its current status."""

    code: str
    title: str
    priority: int
    active: bool
    ratio: float
    accuracy: float
    description: str
    source: str
    status: ViewAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ViewAdjustmentStatus) -> bool:
        match self.status:
            case ViewAdjustmentStatus.DRAFT:
                return next_ == ViewAdjustmentStatus.CLOSED
            case ViewAdjustmentStatus.PENDING:
                match next_:
                    case ViewAdjustmentStatus.SUSPENDED | ViewAdjustmentStatus.CLOSED:
                        return True
                return False
            case ViewAdjustmentStatus.ACTIVE:
                match next_:
                    case ViewAdjustmentStatus.CLOSED:
                        return True
                return False
            case ViewAdjustmentStatus.SUSPENDED:
                return next_ == ViewAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: ViewAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view adjustment'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.accuracy * float(self.priority), 2)

    def copy(self) -> ViewAdjustment:
        return ViewAdjustment(
            code=self.code,
            title=self.title,
            priority=self.priority,
            active=self.active,
            ratio=self.ratio,
            accuracy=self.accuracy,
            description=self.description,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_view_adjustment(code: str, title: str) -> ViewAdjustment:
    """Starts a view adjustment in status draft."""
    return ViewAdjustment(
        code=code,
        title=title,
        priority=0,
        active=False,
        ratio=0.0,
        accuracy=0.0,
        description="",
        source="",
        status=ViewAdjustmentStatus.DRAFT,
    )


class ViewAdjustmentRule(Protocol):
    """A rule a view adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ViewAdjustment) -> list[str]: ...


@dataclass
class ViewAdjustmentDescriptionLengthRule:
    max_length: int

    def check(self, item: ViewAdjustment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAdjustmentAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ViewAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is stale"]
        return []


@dataclass
class ViewAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ViewAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ViewAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewAdjustmentRequiredDescriptionRule:
    message: str

    def check(self, item: ViewAdjustment) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAdjustmentRequiredSourceRule:
    message: str

    def check(self, item: ViewAdjustment) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAdjustmentValidator:
    """Runs every rule of a view adjustment."""

    rules: list[ViewAdjustmentRule]

    def validate(self, item: ViewAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_adjustment_validator() -> ViewAdjustmentValidator:
    return ViewAdjustmentValidator(
        rules=[ViewAdjustmentDescriptionLengthRule(max_length=64), ViewAdjustmentAllowedSourceRule(allowed=["batched", "fallback"]), ViewAdjustmentCodeLengthRule(max_length=80), ViewAdjustmentCodePrefixRule(prefix="Q"), ViewAdjustmentRequiredDescriptionRule(message="view adjustment needs an entry"), ViewAdjustmentRequiredSourceRule(message="view adjustment needs an entry")],
    )


class ViewAdjustmentStore(Protocol):
    """Keeps view adjustments by code."""

    def find(self, code: str) -> ViewAdjustment | None: ...

    def save(self, item: ViewAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewAdjustment]: ...


@dataclass
class MemoryViewAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewAdjustment]
    order: list[str]

    def find(self, code: str) -> ViewAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewAdjustment) -> None:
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

    def list(self) -> list[ViewAdjustment]:
        out: list[ViewAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_adjustment_store() -> ViewAdjustmentStore:
    return MemoryViewAdjustmentStore(items={}, order=[])


@dataclass
class CachedViewAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewAdjustmentStore
    entries: dict[str, ViewAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewAdjustment]:
        return self.inner.list()


def new_cached_view_adjustment_store(
    inner: MemoryViewAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ViewAdjustmentStore:
    return CachedViewAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewAdjustmentQuery:
    """Selects view adjustments. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewAdjustment]) -> list[ViewAdjustment]:
        matched: list[ViewAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_adjustments(store: ViewAdjustmentStore, query: ViewAdjustmentQuery) -> list[ViewAdjustment]:
    return query.apply(store.list())


def view_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_view_adjustment(score: float) -> str:
    """Names the band a view adjustment score falls in."""
    if score < 19.1:
        return "ok"
    if score < 31.5:
        return "minimal"
    if score < 49.1:
        return "high"
    if score < 90.7:
        return "critical"
    return "medium"


def normalize_view_adjustment_code(code: str) -> str:
    """Puts a view adjustment code in its canonical VA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VA-"):
        return clean
    return f"VA-{clean.replace(' ', '-')}"
