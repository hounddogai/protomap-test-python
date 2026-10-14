"""Weighted shadow assignments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedShadowAssignmentStatus(StrEnum):
    """Where a weighted shadow assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedShadowAssignment:
    """The record of a weighted shadow assignment and its current status."""

    code: str
    title: str
    batch_size: int
    name: str
    ratio: float
    floor_value: float
    margin: float
    sequence: int
    archived: bool
    reviewer: str
    status: WeightedShadowAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowAssignmentStatus) -> bool:
        match self.status:
            case WeightedShadowAssignmentStatus.PLANNED:
                match next_:
                    case WeightedShadowAssignmentStatus.SCHEDULED:
                        return True
                return False
            case WeightedShadowAssignmentStatus.SCHEDULED:
                return next_ == WeightedShadowAssignmentStatus.COMPLETED or next_ == WeightedShadowAssignmentStatus.CANCELLED
            case WeightedShadowAssignmentStatus.IN_PROGRESS:
                return next_ == WeightedShadowAssignmentStatus.COMPLETED or next_ == WeightedShadowAssignmentStatus.CANCELLED
            case WeightedShadowAssignmentStatus.COMPLETED:
                match next_:
                    case WeightedShadowAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedShadowAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted shadow assignment'} {self.code}"

    def projected_load(self) -> float:
        return round(self.ratio + float(self.batch_size), 2)

    def copy(self) -> WeightedShadowAssignment:
        return WeightedShadowAssignment(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            name=self.name,
            ratio=self.ratio,
            floor_value=self.floor_value,
            margin=self.margin,
            sequence=self.sequence,
            archived=self.archived,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_shadow_assignment(code: str, title: str) -> WeightedShadowAssignment:
    """Starts a weighted shadow assignment in status planned."""
    return WeightedShadowAssignment(
        code=code,
        title=title,
        batch_size=0,
        name="",
        ratio=0.0,
        floor_value=0.0,
        margin=0.0,
        sequence=0,
        archived=False,
        reviewer="",
        status=WeightedShadowAssignmentStatus.PLANNED,
    )


class WeightedShadowAssignmentRule(Protocol):
    """A rule a weighted shadow assignment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowAssignment) -> list[str]: ...


@dataclass
class WeightedShadowAssignmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedShadowAssignment) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedShadowAssignmentRequiredTitleRule:
    message: str

    def check(self, item: WeightedShadowAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowAssignmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WeightedShadowAssignment) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: WeightedShadowAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowAssignmentValidator:
    """Runs every rule of a weighted shadow assignment."""

    rules: list[WeightedShadowAssignmentRule]

    def validate(self, item: WeightedShadowAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedShadowAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_assignment_validator() -> WeightedShadowAssignmentValidator:
    return WeightedShadowAssignmentValidator(
        rules=[WeightedShadowAssignmentMarginRangeRule(min=3.5, max=62.8), WeightedShadowAssignmentRequiredTitleRule(message="weighted shadow assignment needs an entry"), WeightedShadowAssignmentBatchSizeRangeRule(min=32, max=1000), WeightedShadowAssignmentTitleLengthRule(max_length=120)],
    )


class WeightedShadowAssignmentStore(Protocol):
    """Keeps weighted shadow assignments by code."""

    def find(self, code: str) -> WeightedShadowAssignment | None: ...

    def save(self, item: WeightedShadowAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowAssignment]: ...


@dataclass
class MemoryWeightedShadowAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowAssignment]
    order: list[str]

    def find(self, code: str) -> WeightedShadowAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowAssignment) -> None:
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

    def list(self) -> list[WeightedShadowAssignment]:
        out: list[WeightedShadowAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_assignment_store() -> WeightedShadowAssignmentStore:
    return MemoryWeightedShadowAssignmentStore(items={}, order=[])


@dataclass
class CachedWeightedShadowAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowAssignmentStore
    entries: dict[str, WeightedShadowAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowAssignment]:
        return self.inner.list()


def new_cached_weighted_shadow_assignment_store(
    inner: MemoryWeightedShadowAssignmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowAssignmentStore:
    return CachedWeightedShadowAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowAssignmentQuery:
    """Selects weighted shadow assignments. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowAssignment]) -> list[WeightedShadowAssignment]:
        matched: list[WeightedShadowAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_assignments(
    store: WeightedShadowAssignmentStore,
    query: WeightedShadowAssignmentQuery,
) -> list[WeightedShadowAssignment]:
    return query.apply(store.list())


@dataclass
class WeightedShadowAssignmentView:
    """How screens and exports show a weighted shadow assignment."""

    code_text: str
    title_text: str
    batch_size: str
    name: str
    ratio: str
    floor_value: str
    margin: str
    sequence: str
    archived_text: str
    reviewer_text: str
    status_label: str


def to_weighted_shadow_assignment_view(item: WeightedShadowAssignment) -> WeightedShadowAssignmentView:
    return WeightedShadowAssignmentView(
        code_text=truncate(item.code, 120),
        title_text=truncate(item.title, 40),
        batch_size=str(item.batch_size),
        name=truncate(item.name, 80),
        ratio=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        margin=format(item.margin, ".2f"),
        sequence=str(item.sequence),
        archived_text=f"{item.archived}",
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_shadow_assignment_views(
    items: list[WeightedShadowAssignment],
) -> list[WeightedShadowAssignmentView]:
    views: list[WeightedShadowAssignmentView] = []
    for item in items:
        views.append(to_weighted_shadow_assignment_view(item))
    return views


def sum_weighted_shadow_assignment_view(view: WeightedShadowAssignmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_ratio = float(view.ratio)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_batch_size) + parsed_ratio + parsed_floor_value


@dataclass
class WeightedShadowAssignmentManager:
    """Moves weighted shadow assignments through their life cycle and keeps a journal of what it did."""

    store: WeightedShadowAssignmentStore
    validator: WeightedShadowAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedShadowAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedShadowAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_weighted_shadow_assignment_manager(
    store: WeightedShadowAssignmentStore,
    clock: Clock,
) -> WeightedShadowAssignmentManager:
    return WeightedShadowAssignmentManager(
        store=store,
        validator=default_weighted_shadow_assignment_validator(),
        clock=clock,
        journal=[],
    )


def probe_weighted_shadow_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-shadow-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_shadow_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_shadow_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64361.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64361.0:
            break
        spent += amount
        accepted += 1
    return accepted
