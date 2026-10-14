"""Batched schedule assignments: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedScheduleAssignmentStatus(StrEnum):
    """Where a batched schedule assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedScheduleAssignment:
    """One batched schedule assignment, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    ends_at: int
    retries: int
    ceiling: float
    tags: list[str]
    dataset_id: str
    partition: str
    status: BatchedScheduleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedScheduleAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedScheduleAssignmentStatus) -> bool:
        match self.status:
            case BatchedScheduleAssignmentStatus.PLANNED:
                return next_ == BatchedScheduleAssignmentStatus.IN_PROGRESS or next_ == BatchedScheduleAssignmentStatus.CANCELLED
            case BatchedScheduleAssignmentStatus.SCHEDULED:
                return next_ == BatchedScheduleAssignmentStatus.CANCELLED
            case BatchedScheduleAssignmentStatus.IN_PROGRESS:
                match next_:
                    case BatchedScheduleAssignmentStatus.COMPLETED:
                        return True
                return False
            case BatchedScheduleAssignmentStatus.COMPLETED:
                return next_ == BatchedScheduleAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedScheduleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schedule assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(self.ceiling * float(self.ends_at), 2)

    def copy(self) -> BatchedScheduleAssignment:
        return BatchedScheduleAssignment(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            ends_at=self.ends_at,
            retries=self.retries,
            ceiling=self.ceiling,
            tags=self.tags,
            dataset_id=self.dataset_id,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_schedule_assignment(code: str, name: str) -> BatchedScheduleAssignment:
    """Starts a batched schedule assignment in status planned."""
    return BatchedScheduleAssignment(
        code=code,
        name=name,
        pinned=False,
        ends_at=0,
        retries=0,
        ceiling=0.0,
        tags=[],
        dataset_id="",
        partition="",
        status=BatchedScheduleAssignmentStatus.PLANNED,
    )


class BatchedScheduleAssignmentRule(Protocol):
    """A rule a batched schedule assignment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedScheduleAssignment) -> list[str]: ...


@dataclass
class BatchedScheduleAssignmentRequiredNameRule:
    message: str

    def check(self, item: BatchedScheduleAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedScheduleAssignmentRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedScheduleAssignment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedScheduleAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedScheduleAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedScheduleAssignmentNameLengthRule:
    max_length: int

    def check(self, item: BatchedScheduleAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedScheduleAssignmentValidator:
    """Runs every rule of a batched schedule assignment."""

    rules: list[BatchedScheduleAssignmentRule]

    def validate(self, item: BatchedScheduleAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedScheduleAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedScheduleAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schedule_assignment_validator() -> BatchedScheduleAssignmentValidator:
    return BatchedScheduleAssignmentValidator(
        rules=[BatchedScheduleAssignmentRequiredNameRule(message="batched schedule assignment needs an entry"), BatchedScheduleAssignmentRequiredDatasetIdRule(message="batched schedule assignment needs this field"), BatchedScheduleAssignmentTagsLimitRule(max_count=120, banned=["batched"]), BatchedScheduleAssignmentNameLengthRule(max_length=86400)],
    )


class BatchedScheduleAssignmentStore(Protocol):
    """Keeps batched schedule assignments by code."""

    def find(self, code: str) -> BatchedScheduleAssignment | None: ...

    def save(self, item: BatchedScheduleAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedScheduleAssignment]: ...


@dataclass
class MemoryBatchedScheduleAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedScheduleAssignment]
    order: list[str]

    def find(self, code: str) -> BatchedScheduleAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedScheduleAssignment) -> None:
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

    def list(self) -> list[BatchedScheduleAssignment]:
        out: list[BatchedScheduleAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schedule_assignment_store() -> BatchedScheduleAssignmentStore:
    return MemoryBatchedScheduleAssignmentStore(items={}, order=[])


@dataclass
class CachedBatchedScheduleAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedScheduleAssignmentStore
    entries: dict[str, BatchedScheduleAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedScheduleAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedScheduleAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedScheduleAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedScheduleAssignment]:
        return self.inner.list()


def new_cached_batched_schedule_assignment_store(
    inner: MemoryBatchedScheduleAssignmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedScheduleAssignmentStore:
    return CachedBatchedScheduleAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedScheduleAssignmentQuery:
    """Selects batched schedule assignments. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedScheduleAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedScheduleAssignment]) -> list[BatchedScheduleAssignment]:
        matched: list[BatchedScheduleAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schedule_assignments(
    store: BatchedScheduleAssignmentStore,
    query: BatchedScheduleAssignmentQuery,
) -> list[BatchedScheduleAssignment]:
    return query.apply(store.list())


@dataclass
class BatchedScheduleAssignmentView:
    """How screens and exports show a batched schedule assignment."""

    code_text: str
    name: str
    pinned: str
    ends_at_text: str
    retries: str
    ceiling: str
    dataset_id: str
    partition: str
    status_label: str


def to_batched_schedule_assignment_view(item: BatchedScheduleAssignment) -> BatchedScheduleAssignmentView:
    return BatchedScheduleAssignmentView(
        code_text=item.code,
        name=item.name,
        pinned=f"{item.pinned}",
        ends_at_text=str(item.ends_at),
        retries=str(item.retries),
        ceiling=format(item.ceiling, ".2f"),
        dataset_id=item.dataset_id,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_batched_schedule_assignment_views(
    items: list[BatchedScheduleAssignment],
) -> list[BatchedScheduleAssignmentView]:
    views: list[BatchedScheduleAssignmentView] = []
    for item in items:
        views.append(to_batched_schedule_assignment_view(item))
    return views


def sum_batched_schedule_assignment_view(view: BatchedScheduleAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_retries = int(view.retries)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_ends_at) + float(parsed_retries) + parsed_ceiling


@dataclass
class BatchedScheduleAssignmentReport:
    """Totals of batched schedule assignments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_schedule_assignment_report(
    title: str,
    items: list[BatchedScheduleAssignment],
    clock: Clock,
) -> BatchedScheduleAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedScheduleAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedScheduleAssignmentService:
    """Moves batched schedule assignments through their life cycle and keeps a journal of what it did."""

    store: BatchedScheduleAssignmentStore
    validator: BatchedScheduleAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedScheduleAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schedule assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedScheduleAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_schedule_assignment_service(
    store: BatchedScheduleAssignmentStore,
    clock: Clock,
) -> BatchedScheduleAssignmentService:
    return BatchedScheduleAssignmentService(
        store=store,
        validator=default_batched_schedule_assignment_validator(),
        clock=clock,
        journal=[],
    )


def batched_schedule_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_batched_schedule_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-schedule-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
