"""Idle cluster cycles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class IdleClusterCycleStatus(StrEnum):
    """Where a idle cluster cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IdleClusterCycle:
    """One idle cluster cycle, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    accuracy: float
    retries: int
    unit: str
    priority: int
    timezone: str
    dataset_id: str
    owner_team: str
    status: IdleClusterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterCycleStatus) -> bool:
        match self.status:
            case IdleClusterCycleStatus.PLANNED:
                match next_:
                    case IdleClusterCycleStatus.SCHEDULED | IdleClusterCycleStatus.CANCELLED:
                        return True
                return False
            case IdleClusterCycleStatus.SCHEDULED:
                match next_:
                    case IdleClusterCycleStatus.COMPLETED:
                        return True
                return False
            case IdleClusterCycleStatus.IN_PROGRESS:
                return next_ == IdleClusterCycleStatus.COMPLETED or next_ == IdleClusterCycleStatus.CANCELLED
            case IdleClusterCycleStatus.COMPLETED:
                match next_:
                    case IdleClusterCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> IdleClusterCycle:
        return IdleClusterCycle(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            accuracy=self.accuracy,
            retries=self.retries,
            unit=self.unit,
            priority=self.priority,
            timezone=self.timezone,
            dataset_id=self.dataset_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_idle_cluster_cycle(code: str, title: str) -> IdleClusterCycle:
    """Starts a idle cluster cycle in status planned."""
    return IdleClusterCycle(
        code=code,
        title=title,
        attributes={},
        accuracy=0.0,
        retries=0,
        unit="",
        priority=0,
        timezone="",
        dataset_id="",
        owner_team="",
        status=IdleClusterCycleStatus.PLANNED,
    )


class IdleClusterCycleRule(Protocol):
    """A rule a idle cluster cycle must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterCycle) -> list[str]: ...


@dataclass
class IdleClusterCycleCodePrefixRule:
    prefix: str

    def check(self, item: IdleClusterCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IdleClusterCycleAllowedUnitRule:
    allowed: list[str]

    def check(self, item: IdleClusterCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class IdleClusterCycleCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterCycleValidator:
    """Runs every rule of a idle cluster cycle."""

    rules: list[IdleClusterCycleRule]

    def validate(self, item: IdleClusterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_cycle_validator() -> IdleClusterCycleValidator:
    return IdleClusterCycleValidator(
        rules=[IdleClusterCycleCodePrefixRule(prefix="OPS"), IdleClusterCycleAllowedUnitRule(allowed=["pending", "legacy"]), IdleClusterCycleCodeLengthRule(max_length=32)],
    )


class IdleClusterCycleStore(Protocol):
    """Keeps idle cluster cycles by code."""

    def find(self, code: str) -> IdleClusterCycle | None: ...

    def save(self, item: IdleClusterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterCycle]: ...


@dataclass
class MemoryIdleClusterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterCycle]
    order: list[str]

    def find(self, code: str) -> IdleClusterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterCycle) -> None:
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

    def list(self) -> list[IdleClusterCycle]:
        out: list[IdleClusterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_cycle_store() -> IdleClusterCycleStore:
    return MemoryIdleClusterCycleStore(items={}, order=[])


@dataclass
class CachedIdleClusterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterCycleStore
    entries: dict[str, IdleClusterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterCycle]:
        return self.inner.list()


def new_cached_idle_cluster_cycle_store(
    inner: MemoryIdleClusterCycleStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterCycleStore:
    return CachedIdleClusterCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterCycleQuery:
    """Selects idle cluster cycles. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterCycle]) -> list[IdleClusterCycle]:
        matched: list[IdleClusterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_cycles(store: IdleClusterCycleStore, query: IdleClusterCycleQuery) -> list[IdleClusterCycle]:
    return query.apply(store.list())


@dataclass
class IdleClusterCycleView:
    """How screens and exports show a idle cluster cycle."""

    code: str
    title: str
    accuracy: str
    retries_text: str
    unit: str
    priority_text: str
    timezone_text: str
    dataset_id: str
    owner_team_text: str
    status_label: str


def to_idle_cluster_cycle_view(item: IdleClusterCycle) -> IdleClusterCycleView:
    return IdleClusterCycleView(
        code=item.code,
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        retries_text=str(item.retries),
        unit=truncate(item.unit, 64),
        priority_text=str(item.priority),
        timezone_text=item.timezone,
        dataset_id=item.dataset_id,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_cycle_views(items: list[IdleClusterCycle]) -> list[IdleClusterCycleView]:
    views: list[IdleClusterCycleView] = []
    for item in items:
        views.append(to_idle_cluster_cycle_view(item))
    return views


def sum_idle_cluster_cycle_view(view: IdleClusterCycleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_retries = int(view.retries_text)
    parsed_priority = int(view.priority_text)
    return parsed_accuracy + float(parsed_retries) + float(parsed_priority)


@dataclass
class IdleClusterCycleService:
    """Moves idle cluster cycles through their life cycle and keeps a journal of what it did."""

    store: IdleClusterCycleStore
    validator: IdleClusterCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_idle_cluster_cycle_service(store: IdleClusterCycleStore, clock: Clock) -> IdleClusterCycleService:
    return IdleClusterCycleService(
        store=store,
        validator=default_idle_cluster_cycle_validator(),
        clock=clock,
        journal=[],
    )


def merge_idle_cluster_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
