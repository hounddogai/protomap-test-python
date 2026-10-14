"""Regional join path snapshots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalJoinPathSnapshotStatus(StrEnum):
    """Where a regional join path snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalJoinPathSnapshot:
    """One regional join path snapshot, with what the planners need to act on it."""

    code: str
    name: str
    budget: float
    starts_at: int
    attributes: dict[str, str]
    duration_minutes: int
    partition: str
    status: RegionalJoinPathSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalJoinPathSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalJoinPathSnapshotStatus) -> bool:
        match self.status:
            case RegionalJoinPathSnapshotStatus.OPEN:
                match next_:
                    case RegionalJoinPathSnapshotStatus.REOPENED:
                        return True
                return False
            case RegionalJoinPathSnapshotStatus.IN_REVIEW:
                return next_ == RegionalJoinPathSnapshotStatus.RESOLVED or next_ == RegionalJoinPathSnapshotStatus.ARCHIVED
            case RegionalJoinPathSnapshotStatus.RESOLVED:
                return next_ == RegionalJoinPathSnapshotStatus.REOPENED or next_ == RegionalJoinPathSnapshotStatus.ARCHIVED
            case RegionalJoinPathSnapshotStatus.REOPENED:
                match next_:
                    case RegionalJoinPathSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalJoinPathSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional join path snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - float(self.starts_at), 2)

    def copy(self) -> RegionalJoinPathSnapshot:
        return RegionalJoinPathSnapshot(
            code=self.code,
            name=self.name,
            budget=self.budget,
            starts_at=self.starts_at,
            attributes=self.attributes,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_join_path_snapshot(code: str, name: str) -> RegionalJoinPathSnapshot:
    """Starts a regional join path snapshot in status open."""
    return RegionalJoinPathSnapshot(
        code=code,
        name=name,
        budget=0.0,
        starts_at=0,
        attributes={},
        duration_minutes=0,
        partition="",
        status=RegionalJoinPathSnapshotStatus.OPEN,
    )


class RegionalJoinPathSnapshotRule(Protocol):
    """A rule a regional join path snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]: ...


@dataclass
class RegionalJoinPathSnapshotPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalJoinPathSnapshotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalJoinPathSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalJoinPathSnapshotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RegionalJoinPathSnapshotStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalJoinPathSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalJoinPathSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalJoinPathSnapshotValidator:
    """Runs every rule of a regional join path snapshot."""

    rules: list[RegionalJoinPathSnapshotRule]

    def validate(self, item: RegionalJoinPathSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalJoinPathSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalJoinPathSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_join_path_snapshot_validator() -> RegionalJoinPathSnapshotValidator:
    return RegionalJoinPathSnapshotValidator(
        rules=[RegionalJoinPathSnapshotPartitionLengthRule(max_length=86400), RegionalJoinPathSnapshotDurationMinutesRangeRule(min=64, max=3600), RegionalJoinPathSnapshotCodePrefixRule(prefix="OPS"), RegionalJoinPathSnapshotBudgetRangeRule(min=0.6, max=3070.8), RegionalJoinPathSnapshotStartsAtRangeRule(min=255, max=86400), RegionalJoinPathSnapshotCodeLengthRule(max_length=1000)],
    )


class RegionalJoinPathSnapshotStore(Protocol):
    """Keeps regional join path snapshots by code."""

    def find(self, code: str) -> RegionalJoinPathSnapshot | None: ...

    def save(self, item: RegionalJoinPathSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalJoinPathSnapshot]: ...


@dataclass
class MemoryRegionalJoinPathSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalJoinPathSnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalJoinPathSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalJoinPathSnapshot) -> None:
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

    def list(self) -> list[RegionalJoinPathSnapshot]:
        out: list[RegionalJoinPathSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_join_path_snapshot_store() -> RegionalJoinPathSnapshotStore:
    return MemoryRegionalJoinPathSnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalJoinPathSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalJoinPathSnapshotStore
    entries: dict[str, RegionalJoinPathSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalJoinPathSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalJoinPathSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalJoinPathSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalJoinPathSnapshot]:
        return self.inner.list()


def new_cached_regional_join_path_snapshot_store(
    inner: MemoryRegionalJoinPathSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalJoinPathSnapshotStore:
    return CachedRegionalJoinPathSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalJoinPathSnapshotQuery:
    """Selects regional join path snapshots. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalJoinPathSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalJoinPathSnapshot]) -> list[RegionalJoinPathSnapshot]:
        matched: list[RegionalJoinPathSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_join_path_snapshots(
    store: RegionalJoinPathSnapshotStore,
    query: RegionalJoinPathSnapshotQuery,
) -> list[RegionalJoinPathSnapshot]:
    return query.apply(store.list())


@dataclass
class RegionalJoinPathSnapshotView:
    """How screens and exports show a regional join path snapshot."""

    code: str
    name: str
    budget: str
    starts_at_text: str
    duration_minutes: str
    partition: str
    status_label: str


def to_regional_join_path_snapshot_view(item: RegionalJoinPathSnapshot) -> RegionalJoinPathSnapshotView:
    return RegionalJoinPathSnapshotView(
        code=item.code,
        name=truncate(item.name, 80),
        budget=format(item.budget, ".2f"),
        starts_at_text=str(item.starts_at),
        duration_minutes=str(item.duration_minutes),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_regional_join_path_snapshot_views(
    items: list[RegionalJoinPathSnapshot],
) -> list[RegionalJoinPathSnapshotView]:
    views: list[RegionalJoinPathSnapshotView] = []
    for item in items:
        views.append(to_regional_join_path_snapshot_view(item))
    return views


def sum_regional_join_path_snapshot_view(view: RegionalJoinPathSnapshotView) -> float:
    parsed_budget = float(view.budget)
    parsed_starts_at = int(view.starts_at_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_budget + float(parsed_starts_at) + float(parsed_duration_minutes)


@dataclass
class RegionalJoinPathSnapshotDesk:
    """Moves regional join path snapshots through their life cycle and keeps a journal of what it did."""

    store: RegionalJoinPathSnapshotStore
    validator: RegionalJoinPathSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalJoinPathSnapshotStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional join path snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalJoinPathSnapshotStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_join_path_snapshot_desk(
    store: RegionalJoinPathSnapshotStore,
    clock: Clock,
) -> RegionalJoinPathSnapshotDesk:
    return RegionalJoinPathSnapshotDesk(
        store=store,
        validator=default_regional_join_path_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def probe_regional_join_path_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-join-path-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_join_path_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_join_path_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_join_path_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43981.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43981.0:
            break
        spent += amount
        accepted += 1
    return accepted
