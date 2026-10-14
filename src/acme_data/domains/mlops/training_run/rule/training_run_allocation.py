"""Training run allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TrainingRunAllocationStatus(StrEnum):
    """Where a training run allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TrainingRunAllocation:
    """A training run allocation as the training run team keeps it."""

    code: str
    name: str
    sequence: int
    starts_at: int
    ratio: float
    expires_at: int
    owner_id: str
    owner_team: str
    status: TrainingRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunAllocationStatus) -> bool:
        match self.status:
            case TrainingRunAllocationStatus.PLANNED:
                return next_ == TrainingRunAllocationStatus.CANCELLED
            case TrainingRunAllocationStatus.SCHEDULED:
                return next_ == TrainingRunAllocationStatus.IN_PROGRESS
            case TrainingRunAllocationStatus.IN_PROGRESS:
                return next_ == TrainingRunAllocationStatus.CANCELLED
            case TrainingRunAllocationStatus.COMPLETED:
                return next_ == TrainingRunAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: TrainingRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'training run allocation'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) + self.ratio, 2)

    def copy(self) -> TrainingRunAllocation:
        return TrainingRunAllocation(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            starts_at=self.starts_at,
            ratio=self.ratio,
            expires_at=self.expires_at,
            owner_id=self.owner_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_training_run_allocation(code: str, name: str) -> TrainingRunAllocation:
    """Starts a training run allocation in status planned."""
    return TrainingRunAllocation(
        code=code,
        name=name,
        sequence=0,
        starts_at=0,
        ratio=0.0,
        expires_at=0,
        owner_id="",
        owner_team="",
        status=TrainingRunAllocationStatus.PLANNED,
    )


class TrainingRunAllocationRule(Protocol):
    """A rule a training run allocation must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunAllocation) -> list[str]: ...


@dataclass
class TrainingRunAllocationRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAllocationRequiredOwnerTeamRule:
    message: str

    def check(self, item: TrainingRunAllocation) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAllocationSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunAllocation) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunAllocationRequiredOwnerIdRule:
    message: str

    def check(self, item: TrainingRunAllocation) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAllocationStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunAllocation) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunAllocationValidator:
    """Runs every rule of a training run allocation."""

    rules: list[TrainingRunAllocationRule]

    def validate(self, item: TrainingRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_allocation_validator() -> TrainingRunAllocationValidator:
    return TrainingRunAllocationValidator(
        rules=[TrainingRunAllocationRequiredCodeRule(message="training run allocation needs a value"), TrainingRunAllocationRequiredOwnerTeamRule(message="training run allocation needs an entry"), TrainingRunAllocationSequenceRangeRule(min=80, max=86400), TrainingRunAllocationRequiredOwnerIdRule(message="training run allocation needs an entry"), TrainingRunAllocationStartsAtRangeRule(min=1000, max=3600)],
    )


class TrainingRunAllocationStore(Protocol):
    """Keeps training run allocations by code."""

    def find(self, code: str) -> TrainingRunAllocation | None: ...

    def save(self, item: TrainingRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunAllocation]: ...


@dataclass
class MemoryTrainingRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunAllocation]
    order: list[str]

    def find(self, code: str) -> TrainingRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunAllocation) -> None:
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

    def list(self) -> list[TrainingRunAllocation]:
        out: list[TrainingRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_allocation_store() -> TrainingRunAllocationStore:
    return MemoryTrainingRunAllocationStore(items={}, order=[])


@dataclass
class CachedTrainingRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunAllocationStore
    entries: dict[str, TrainingRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunAllocation]:
        return self.inner.list()


def new_cached_training_run_allocation_store(
    inner: MemoryTrainingRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunAllocationStore:
    return CachedTrainingRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunAllocationQuery:
    """Selects training run allocations. Empty fields match all."""

    owner_team: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunAllocation]) -> list[TrainingRunAllocation]:
        matched: list[TrainingRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_allocations(
    store: TrainingRunAllocationStore,
    query: TrainingRunAllocationQuery,
) -> list[TrainingRunAllocation]:
    return query.apply(store.list())


@dataclass
class TrainingRunAllocationView:
    """How screens and exports show a training run allocation."""

    code: str
    name_text: str
    sequence: str
    starts_at: str
    ratio: str
    expires_at: str
    owner_id_text: str
    owner_team_text: str
    status_label: str


def to_training_run_allocation_view(item: TrainingRunAllocation) -> TrainingRunAllocationView:
    return TrainingRunAllocationView(
        code=item.code,
        name_text=truncate(item.name, 40),
        sequence=str(item.sequence),
        starts_at=str(item.starts_at),
        ratio=format(item.ratio, ".2f"),
        expires_at=str(item.expires_at),
        owner_id_text=item.owner_id,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_training_run_allocation_views(items: list[TrainingRunAllocation]) -> list[TrainingRunAllocationView]:
    views: list[TrainingRunAllocationView] = []
    for item in items:
        views.append(to_training_run_allocation_view(item))
    return views


def sum_training_run_allocation_view(view: TrainingRunAllocationView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio)
    return float(parsed_sequence) + float(parsed_starts_at) + parsed_ratio


@dataclass
class TrainingRunAllocationWorkflow:
    """Moves training run allocations through their life cycle and keeps a journal of what it did."""

    store: TrainingRunAllocationStore
    validator: TrainingRunAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_training_run_allocation_workflow(
    store: TrainingRunAllocationStore,
    clock: Clock,
) -> TrainingRunAllocationWorkflow:
    return TrainingRunAllocationWorkflow(
        store=store,
        validator=default_training_run_allocation_validator(),
        clock=clock,
        journal=[],
    )


def merge_training_run_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_training_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_training_run_allocation_code(code: str) -> str:
    """Puts a training run allocation code in its canonical TRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRA-"):
        return clean
    return f"TRA-{clean.replace(' ', '-')}"
