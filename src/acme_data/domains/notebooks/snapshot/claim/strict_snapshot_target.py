"""Strict snapshot targets: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class StrictSnapshotTargetStatus(StrEnum):
    """Where a strict snapshot target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictSnapshotTarget:
    """One strict snapshot target, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    revision: int
    contact_email: str
    attempts: int
    status: StrictSnapshotTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotTargetStatus) -> bool:
        match self.status:
            case StrictSnapshotTargetStatus.IDLE:
                match next_:
                    case StrictSnapshotTargetStatus.WARMING:
                        return True
                return False
            case StrictSnapshotTargetStatus.WARMING:
                return next_ == StrictSnapshotTargetStatus.READY
            case StrictSnapshotTargetStatus.READY:
                match next_:
                    case StrictSnapshotTargetStatus.DRAINING:
                        return True
                return False
            case StrictSnapshotTargetStatus.DRAINING:
                return next_ == StrictSnapshotTargetStatus.STOPPED
        return False

    def move_to(self, next_: StrictSnapshotTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_load(self) -> float:
        return round(float(self.attempts) - float(self.revision), 2)

    def copy(self) -> StrictSnapshotTarget:
        return StrictSnapshotTarget(
            code=self.code,
            name=self.name,
            category=self.category,
            revision=self.revision,
            contact_email=self.contact_email,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_snapshot_target(code: str, name: str) -> StrictSnapshotTarget:
    """Starts a strict snapshot target in status idle."""
    return StrictSnapshotTarget(
        code=code,
        name=name,
        category="",
        revision=0,
        contact_email="",
        attempts=0,
        status=StrictSnapshotTargetStatus.IDLE,
    )


class StrictSnapshotTargetRule(Protocol):
    """A rule a strict snapshot target must pass. Check returns its problems, or none."""

    def check(self, item: StrictSnapshotTarget) -> list[str]: ...


@dataclass
class StrictSnapshotTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: StrictSnapshotTarget) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictSnapshotTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictSnapshotTarget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictSnapshotTargetCodeLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotTargetNameLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotTargetValidator:
    """Runs every rule of a strict snapshot target."""

    rules: list[StrictSnapshotTargetRule]

    def validate(self, item: StrictSnapshotTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSnapshotTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSnapshotTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_snapshot_target_validator() -> StrictSnapshotTargetValidator:
    return StrictSnapshotTargetValidator(
        rules=[StrictSnapshotTargetAttemptsRangeRule(min=32, max=80), StrictSnapshotTargetRevisionRangeRule(min=16, max=86400), StrictSnapshotTargetCodeLengthRule(max_length=16), StrictSnapshotTargetNameLengthRule(max_length=64)],
    )


class StrictSnapshotTargetStore(Protocol):
    """Keeps strict snapshot targets by code."""

    def find(self, code: str) -> StrictSnapshotTarget | None: ...

    def save(self, item: StrictSnapshotTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotTarget]: ...


@dataclass
class MemoryStrictSnapshotTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotTarget]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotTarget) -> None:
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

    def list(self) -> list[StrictSnapshotTarget]:
        out: list[StrictSnapshotTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_target_store() -> StrictSnapshotTargetStore:
    return MemoryStrictSnapshotTargetStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotTargetStore
    entries: dict[str, StrictSnapshotTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotTarget]:
        return self.inner.list()


def new_cached_strict_snapshot_target_store(
    inner: MemoryStrictSnapshotTargetStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotTargetStore:
    return CachedStrictSnapshotTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotTargetQuery:
    """Selects strict snapshot targets. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotTarget]) -> list[StrictSnapshotTarget]:
        matched: list[StrictSnapshotTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_targets(
    store: StrictSnapshotTargetStore,
    query: StrictSnapshotTargetQuery,
) -> list[StrictSnapshotTarget]:
    return query.apply(store.list())


@dataclass
class StrictSnapshotTargetView:
    """How screens and exports show a strict snapshot target."""

    code: str
    name: str
    category: str
    revision: str
    contact_email: str
    attempts: str
    status_label: str


def to_strict_snapshot_target_view(item: StrictSnapshotTarget) -> StrictSnapshotTargetView:
    return StrictSnapshotTargetView(
        code=item.code,
        name=item.name,
        category=truncate(item.category, 40),
        revision=str(item.revision),
        contact_email=item.contact_email,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_target_views(items: list[StrictSnapshotTarget]) -> list[StrictSnapshotTargetView]:
    views: list[StrictSnapshotTargetView] = []
    for item in items:
        views.append(to_strict_snapshot_target_view(item))
    return views


def sum_strict_snapshot_target_view(view: StrictSnapshotTargetView) -> float:
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts)
    return float(parsed_revision) + float(parsed_attempts)


def strict_snapshot_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_strict_snapshot_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
