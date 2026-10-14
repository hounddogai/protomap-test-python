"""Mapping milestones: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class MappingMilestoneStatus(StrEnum):
    """Where a mapping milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingMilestone:
    """A mapping milestone. Its code is unique within a tenant."""

    code: str
    title: str
    duration_minutes: int
    source: str
    maximum: float
    tags: list[str]
    amount: float
    partition: str
    status: MappingMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingMilestoneStatus) -> bool:
        match self.status:
            case MappingMilestoneStatus.REQUESTED:
                match next_:
                    case MappingMilestoneStatus.GRANTED:
                        return True
                return False
            case MappingMilestoneStatus.GRANTED:
                match next_:
                    case MappingMilestoneStatus.REVOKED | MappingMilestoneStatus.EXPIRED:
                        return True
                return False
            case MappingMilestoneStatus.REVOKED:
                match next_:
                    case MappingMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'mapping milestone'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.amount + float(self.duration_minutes), 2)

    def copy(self) -> MappingMilestone:
        return MappingMilestone(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            source=self.source,
            maximum=self.maximum,
            tags=self.tags,
            amount=self.amount,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_mapping_milestone(code: str, title: str) -> MappingMilestone:
    """Starts a mapping milestone in status requested."""
    return MappingMilestone(
        code=code,
        title=title,
        duration_minutes=0,
        source="",
        maximum=0.0,
        tags=[],
        amount=0.0,
        partition="",
        status=MappingMilestoneStatus.REQUESTED,
    )


class MappingMilestoneRule(Protocol):
    """A rule a mapping milestone must pass. Check returns its problems, or none."""

    def check(self, item: MappingMilestone) -> list[str]: ...


@dataclass
class MappingMilestoneSourceLengthRule:
    max_length: int

    def check(self, item: MappingMilestone) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingMilestoneDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: MappingMilestone) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class MappingMilestoneRequiredCodeRule:
    message: str

    def check(self, item: MappingMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingMilestonePartitionLengthRule:
    max_length: int

    def check(self, item: MappingMilestone) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: MappingMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingMilestoneValidator:
    """Runs every rule of a mapping milestone."""

    rules: list[MappingMilestoneRule]

    def validate(self, item: MappingMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_milestone_validator() -> MappingMilestoneValidator:
    return MappingMilestoneValidator(
        rules=[MappingMilestoneSourceLengthRule(max_length=120), MappingMilestoneDurationMinutesRangeRule(min=255, max=86400), MappingMilestoneRequiredCodeRule(message="mapping milestone needs a value"), MappingMilestonePartitionLengthRule(max_length=80), MappingMilestoneTitleLengthRule(max_length=80)],
    )


class MappingMilestoneStore(Protocol):
    """Keeps mapping milestones by code."""

    def find(self, code: str) -> MappingMilestone | None: ...

    def save(self, item: MappingMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingMilestone]: ...


@dataclass
class MemoryMappingMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingMilestone]
    order: list[str]

    def find(self, code: str) -> MappingMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingMilestone) -> None:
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

    def list(self) -> list[MappingMilestone]:
        out: list[MappingMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_milestone_store() -> MappingMilestoneStore:
    return MemoryMappingMilestoneStore(items={}, order=[])


@dataclass
class CachedMappingMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingMilestoneStore
    entries: dict[str, MappingMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingMilestone]:
        return self.inner.list()


def new_cached_mapping_milestone_store(
    inner: MemoryMappingMilestoneStore,
    ttl: int,
    clock: Clock,
) -> MappingMilestoneStore:
    return CachedMappingMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingMilestoneQuery:
    """Selects mapping milestones. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingMilestone]) -> list[MappingMilestone]:
        matched: list[MappingMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_milestones(store: MappingMilestoneStore, query: MappingMilestoneQuery) -> list[MappingMilestone]:
    return query.apply(store.list())


@dataclass
class MappingMilestoneWorkflow:
    """Moves mapping milestones through their life cycle and keeps a journal of what it did."""

    store: MappingMilestoneStore
    validator: MappingMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_mapping_milestone_workflow(store: MappingMilestoneStore, clock: Clock) -> MappingMilestoneWorkflow:
    return MappingMilestoneWorkflow(
        store=store,
        validator=default_mapping_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_mapping_milestone(score: float) -> str:
    """Names the band a mapping milestone score falls in."""
    if score < 35.9:
        return "elevated"
    if score < 43.5:
        return "critical"
    if score < 51.0:
        return "minimal"
    return "ok"


def mapping_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
