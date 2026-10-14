"""Idle cluster assignments: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterAssignmentStatus(StrEnum):
    """Where a idle cluster assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterAssignment:
    """One idle cluster assignment, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    score: float
    quantity: int
    tags: list[str]
    window_days: int
    margin: float
    title: str
    attempts: int
    notes: str
    status: IdleClusterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterAssignmentStatus) -> bool:
        match self.status:
            case IdleClusterAssignmentStatus.DRAFT:
                return next_ == IdleClusterAssignmentStatus.PENDING
            case IdleClusterAssignmentStatus.PENDING:
                return next_ == IdleClusterAssignmentStatus.ACTIVE
            case IdleClusterAssignmentStatus.ACTIVE:
                return next_ == IdleClusterAssignmentStatus.SUSPENDED
            case IdleClusterAssignmentStatus.SUSPENDED:
                match next_:
                    case IdleClusterAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.score - float(self.quantity), 2)

    def copy(self) -> IdleClusterAssignment:
        return IdleClusterAssignment(
            code=self.code,
            name=self.name,
            cost=self.cost,
            score=self.score,
            quantity=self.quantity,
            tags=self.tags,
            window_days=self.window_days,
            margin=self.margin,
            title=self.title,
            attempts=self.attempts,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_idle_cluster_assignment(code: str, name: str) -> IdleClusterAssignment:
    """Starts a idle cluster assignment in status draft."""
    return IdleClusterAssignment(
        code=code,
        name=name,
        cost=0.0,
        score=0.0,
        quantity=0,
        tags=[],
        window_days=0,
        margin=0.0,
        title="",
        attempts=0,
        notes="",
        status=IdleClusterAssignmentStatus.DRAFT,
    )


class IdleClusterAssignmentRule(Protocol):
    """A rule a idle cluster assignment must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterAssignment) -> list[str]: ...


@dataclass
class IdleClusterAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterAssignment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterAssignmentNotesLengthRule:
    max_length: int

    def check(self, item: IdleClusterAssignment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: IdleClusterAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class IdleClusterAssignmentRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAssignmentValidator:
    """Runs every rule of a idle cluster assignment."""

    rules: list[IdleClusterAssignmentRule]

    def validate(self, item: IdleClusterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_assignment_validator() -> IdleClusterAssignmentValidator:
    return IdleClusterAssignmentValidator(
        rules=[IdleClusterAssignmentScoreRangeRule(min=0.5, max=3321.1), IdleClusterAssignmentNotesLengthRule(max_length=3600), IdleClusterAssignmentAllowedTitleRule(allowed=[]), IdleClusterAssignmentRequiredTitleRule(message="idle cluster assignment needs an entry")],
    )


class IdleClusterAssignmentStore(Protocol):
    """Keeps idle cluster assignments by code."""

    def find(self, code: str) -> IdleClusterAssignment | None: ...

    def save(self, item: IdleClusterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterAssignment]: ...


@dataclass
class MemoryIdleClusterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterAssignment]
    order: list[str]

    def find(self, code: str) -> IdleClusterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterAssignment) -> None:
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

    def list(self) -> list[IdleClusterAssignment]:
        out: list[IdleClusterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_assignment_store() -> IdleClusterAssignmentStore:
    return MemoryIdleClusterAssignmentStore(items={}, order=[])


@dataclass
class CachedIdleClusterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterAssignmentStore
    entries: dict[str, IdleClusterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterAssignment]:
        return self.inner.list()


def new_cached_idle_cluster_assignment_store(
    inner: MemoryIdleClusterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterAssignmentStore:
    return CachedIdleClusterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterAssignmentQuery:
    """Selects idle cluster assignments. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterAssignment]) -> list[IdleClusterAssignment]:
        matched: list[IdleClusterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_assignments(
    store: IdleClusterAssignmentStore,
    query: IdleClusterAssignmentQuery,
) -> list[IdleClusterAssignment]:
    return query.apply(store.list())


class IdleClusterAssignmentAdjuster(Protocol):
    """One step of the idle cluster assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterAssignment, value: float) -> float: ...


@dataclass
class MinimumIdleClusterAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingIdleClusterAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentIdleClusterAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIdleClusterAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIdleClusterAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIdleClusterAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterAssignmentEngine:
    """Runs the idle cluster assignment steps in order and keeps a trace of each."""

    steps: list[IdleClusterAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterAssignment) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_assignment_engine(flags: Registry) -> IdleClusterAssignmentEngine:
    return IdleClusterAssignmentEngine(
        steps=[MinimumIdleClusterAssignmentAdjuster(minimum=4.7), RoundingIdleClusterAssignmentAdjuster(step=0.05), PercentIdleClusterAssignmentAdjuster(percent=18.3), FlaggedIdleClusterAssignmentAdjuster(flags=flags, flag="idle-cluster-assignment-capped", percent=-8.6), CapIdleClusterAssignmentAdjuster(cap=41331.0), TieredIdleClusterAssignmentAdjuster(bounds=[1388.0, 3382.0, 6098.0, 9876.0], rates=[1.17, 1.02, 1.09, 1.14])],
        trace=[],
        floor=2.2,
        ceiling=38405.6,
    )


@dataclass
class IdleClusterAssignmentView:
    """How screens and exports show a idle cluster assignment."""

    code: str
    name_text: str
    cost: str
    score_text: str
    quantity_text: str
    window_days: str
    margin: str
    title: str
    attempts: str
    notes: str
    status_label: str


def to_idle_cluster_assignment_view(item: IdleClusterAssignment) -> IdleClusterAssignmentView:
    return IdleClusterAssignmentView(
        code=item.code,
        name_text=item.name,
        cost=format(item.cost, ".2f"),
        score_text=format(item.score, ".2f"),
        quantity_text=str(item.quantity),
        window_days=str(item.window_days),
        margin=format(item.margin, ".2f"),
        title=item.title,
        attempts=str(item.attempts),
        notes=truncate(item.notes, 80),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_assignment_views(items: list[IdleClusterAssignment]) -> list[IdleClusterAssignmentView]:
    views: list[IdleClusterAssignmentView] = []
    for item in items:
        views.append(to_idle_cluster_assignment_view(item))
    return views


def sum_idle_cluster_assignment_view(view: IdleClusterAssignmentView) -> float:
    parsed_cost = float(view.cost)
    parsed_score = float(view.score_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_cost + parsed_score + float(parsed_quantity)


@dataclass
class IdleClusterAssignmentService:
    """Moves idle cluster assignments through their life cycle and keeps a journal of what it did."""

    store: IdleClusterAssignmentStore
    validator: IdleClusterAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_idle_cluster_assignment_service(
    store: IdleClusterAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterAssignmentService:
    return IdleClusterAssignmentService(
        store=store,
        validator=default_idle_cluster_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_assignment_engine(flags),
    )


def merge_idle_cluster_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_idle_cluster_assignment(score: float) -> str:
    """Names the band a idle cluster assignment score falls in."""
    if score < 35.4:
        return "high"
    if score < 41.8:
        return "watch"
    if score < 77.7:
        return "critical"
    return "low"
