"""Measure milestones: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MeasureMilestoneStatus(StrEnum):
    """Where a measure milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MeasureMilestone:
    """A measure milestone as the measure team keeps it."""

    code: str
    title: str
    dataset_id: str
    label: str
    approved: bool
    score: float
    status: MeasureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MeasureMilestoneStatus) -> bool:
        match self.status:
            case MeasureMilestoneStatus.DRAFT:
                return next_ == MeasureMilestoneStatus.ACTIVE
            case MeasureMilestoneStatus.PENDING:
                match next_:
                    case MeasureMilestoneStatus.ACTIVE | MeasureMilestoneStatus.CLOSED:
                        return True
                return False
            case MeasureMilestoneStatus.ACTIVE:
                return next_ == MeasureMilestoneStatus.SUSPENDED
            case MeasureMilestoneStatus.SUSPENDED:
                match next_:
                    case MeasureMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'measure milestone'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> MeasureMilestone:
        return MeasureMilestone(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            label=self.label,
            approved=self.approved,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_milestone(code: str, title: str) -> MeasureMilestone:
    """Starts a measure milestone in status draft."""
    return MeasureMilestone(
        code=code,
        title=title,
        dataset_id="",
        label="",
        approved=False,
        score=0.0,
        status=MeasureMilestoneStatus.DRAFT,
    )


class MeasureMilestoneRule(Protocol):
    """A rule a measure milestone must pass. Check returns its problems, or none."""

    def check(self, item: MeasureMilestone) -> list[str]: ...


@dataclass
class MeasureMilestoneRequiredDatasetIdRule:
    message: str

    def check(self, item: MeasureMilestone) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: MeasureMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: MeasureMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureMilestoneValidator:
    """Runs every rule of a measure milestone."""

    rules: list[MeasureMilestoneRule]

    def validate(self, item: MeasureMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_milestone_validator() -> MeasureMilestoneValidator:
    return MeasureMilestoneValidator(
        rules=[MeasureMilestoneRequiredDatasetIdRule(message="measure milestone needs a value"), MeasureMilestoneCodeLengthRule(max_length=255), MeasureMilestoneTitleLengthRule(max_length=16)],
    )


class MeasureMilestoneStore(Protocol):
    """Keeps measure milestones by code."""

    def find(self, code: str) -> MeasureMilestone | None: ...

    def save(self, item: MeasureMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureMilestone]: ...


@dataclass
class MemoryMeasureMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureMilestone]
    order: list[str]

    def find(self, code: str) -> MeasureMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureMilestone) -> None:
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

    def list(self) -> list[MeasureMilestone]:
        out: list[MeasureMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_milestone_store() -> MeasureMilestoneStore:
    return MemoryMeasureMilestoneStore(items={}, order=[])


@dataclass
class CachedMeasureMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureMilestoneStore
    entries: dict[str, MeasureMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureMilestone]:
        return self.inner.list()


def new_cached_measure_milestone_store(
    inner: MemoryMeasureMilestoneStore,
    ttl: int,
    clock: Clock,
) -> MeasureMilestoneStore:
    return CachedMeasureMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureMilestoneQuery:
    """Selects measure milestones. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureMilestone]) -> list[MeasureMilestone]:
        matched: list[MeasureMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_milestones(store: MeasureMilestoneStore, query: MeasureMilestoneQuery) -> list[MeasureMilestone]:
    return query.apply(store.list())


@dataclass
class MeasureMilestoneView:
    """How screens and exports show a measure milestone."""

    code: str
    title: str
    dataset_id: str
    label_text: str
    approved_text: str
    score: str
    status_label: str


def to_measure_milestone_view(item: MeasureMilestone) -> MeasureMilestoneView:
    return MeasureMilestoneView(
        code=item.code,
        title=truncate(item.title, 80),
        dataset_id=item.dataset_id,
        label_text=item.label,
        approved_text=f"{item.approved}",
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_milestone_views(items: list[MeasureMilestone]) -> list[MeasureMilestoneView]:
    views: list[MeasureMilestoneView] = []
    for item in items:
        views.append(to_measure_milestone_view(item))
    return views


def sum_measure_milestone_view(view: MeasureMilestoneView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class MeasureMilestoneCoordinator:
    """Moves measure milestones through their life cycle and keeps a journal of what it did."""

    store: MeasureMilestoneStore
    validator: MeasureMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureMilestoneStatus.CLOSED)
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


def new_measure_milestone_coordinator(store: MeasureMilestoneStore, clock: Clock) -> MeasureMilestoneCoordinator:
    return MeasureMilestoneCoordinator(
        store=store,
        validator=default_measure_milestone_validator(),
        clock=clock,
        journal=[],
    )


def measure_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_measure_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_measure_milestone(score: float) -> str:
    """Names the band a measure milestone score falls in."""
    if score < 15.6:
        return "watch"
    if score < 79.6:
        return "critical"
    if score < 86.1:
        return "elevated"
    if score < 95.5:
        return "minimal"
    return "high"
