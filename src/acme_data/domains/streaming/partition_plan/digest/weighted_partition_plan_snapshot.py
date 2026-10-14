"""Weighted partition plan snapshots: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.record_item.default_dead_letter_segment import (
    default_dead_letter_segment_bucket,
)
from acme_data.domains.streaming.dead_letter.record_item.global_dead_letter_preference import (
    GlobalDeadLetterPreference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedPartitionPlanSnapshotStatus(StrEnum):
    """Where a weighted partition plan snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedPartitionPlanSnapshot:
    """One weighted partition plan snapshot, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    accuracy: float
    schema_version: int
    category: str
    status: WeightedPartitionPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPartitionPlanSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedPartitionPlanSnapshotStatus) -> bool:
        match self.status:
            case WeightedPartitionPlanSnapshotStatus.CREATED:
                return next_ == WeightedPartitionPlanSnapshotStatus.PUBLISHED or next_ == WeightedPartitionPlanSnapshotStatus.RETIRED
            case WeightedPartitionPlanSnapshotStatus.VALIDATED:
                match next_:
                    case WeightedPartitionPlanSnapshotStatus.PUBLISHED:
                        return True
                return False
            case WeightedPartitionPlanSnapshotStatus.PUBLISHED:
                match next_:
                    case WeightedPartitionPlanSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedPartitionPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted partition plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(self.accuracy * float(self.sequence), 2)

    def copy(self) -> WeightedPartitionPlanSnapshot:
        return WeightedPartitionPlanSnapshot(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_partition_plan_snapshot(code: str, name: str) -> WeightedPartitionPlanSnapshot:
    """Starts a weighted partition plan snapshot in status created."""
    return WeightedPartitionPlanSnapshot(
        code=code,
        name=name,
        sequence=0,
        accuracy=0.0,
        schema_version=0,
        category="",
        status=WeightedPartitionPlanSnapshotStatus.CREATED,
    )


class WeightedPartitionPlanSnapshotRule(Protocol):
    """A rule a weighted partition plan snapshot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPartitionPlanSnapshot) -> list[str]: ...


@dataclass
class WeightedPartitionPlanSnapshotSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedPartitionPlanSnapshot) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedPartitionPlanSnapshotRequiredCategoryRule:
    message: str

    def check(self, item: WeightedPartitionPlanSnapshot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanSnapshotRequiredCodeRule:
    message: str

    def check(self, item: WeightedPartitionPlanSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: WeightedPartitionPlanSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedPartitionPlanSnapshotValidator:
    """Runs every rule of a weighted partition plan snapshot."""

    rules: list[WeightedPartitionPlanSnapshotRule]

    def validate(self, item: WeightedPartitionPlanSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedPartitionPlanSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPartitionPlanSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_partition_plan_snapshot_validator() -> WeightedPartitionPlanSnapshotValidator:
    return WeightedPartitionPlanSnapshotValidator(
        rules=[WeightedPartitionPlanSnapshotSchemaVersionRangeRule(min=3600, max=86400), WeightedPartitionPlanSnapshotRequiredCategoryRule(message="weighted partition plan snapshot needs an entry"), WeightedPartitionPlanSnapshotRequiredCodeRule(message="weighted partition plan snapshot needs a value"), WeightedPartitionPlanSnapshotCodePrefixRule(prefix="ACM")],
    )


class WeightedPartitionPlanSnapshotStore(Protocol):
    """Keeps weighted partition plan snapshots by code."""

    def find(self, code: str) -> WeightedPartitionPlanSnapshot | None: ...

    def save(self, item: WeightedPartitionPlanSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPartitionPlanSnapshot]: ...


@dataclass
class MemoryWeightedPartitionPlanSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPartitionPlanSnapshot]
    order: list[str]

    def find(self, code: str) -> WeightedPartitionPlanSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPartitionPlanSnapshot) -> None:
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

    def list(self) -> list[WeightedPartitionPlanSnapshot]:
        out: list[WeightedPartitionPlanSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_partition_plan_snapshot_store() -> WeightedPartitionPlanSnapshotStore:
    return MemoryWeightedPartitionPlanSnapshotStore(items={}, order=[])


@dataclass
class CachedWeightedPartitionPlanSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPartitionPlanSnapshotStore
    entries: dict[str, WeightedPartitionPlanSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPartitionPlanSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPartitionPlanSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPartitionPlanSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPartitionPlanSnapshot]:
        return self.inner.list()


def new_cached_weighted_partition_plan_snapshot_store(
    inner: MemoryWeightedPartitionPlanSnapshotStore,
    ttl: int,
    clock: Clock,
) -> WeightedPartitionPlanSnapshotStore:
    return CachedWeightedPartitionPlanSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPartitionPlanSnapshotQuery:
    """Selects weighted partition plan snapshots. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPartitionPlanSnapshot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPartitionPlanSnapshot]) -> list[WeightedPartitionPlanSnapshot]:
        matched: list[WeightedPartitionPlanSnapshot] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_partition_plan_snapshots(
    store: WeightedPartitionPlanSnapshotStore,
    query: WeightedPartitionPlanSnapshotQuery,
) -> list[WeightedPartitionPlanSnapshot]:
    return query.apply(store.list())


@dataclass
class WeightedPartitionPlanSnapshotDesk:
    """Moves weighted partition plan snapshots through their life cycle and keeps a journal of what it did."""

    store: WeightedPartitionPlanSnapshotStore
    validator: WeightedPartitionPlanSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedPartitionPlanSnapshotStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedPartitionPlanSnapshotStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_weighted_partition_plan_snapshot_desk(
    store: WeightedPartitionPlanSnapshotStore,
    clock: Clock,
) -> WeightedPartitionPlanSnapshotDesk:
    return WeightedPartitionPlanSnapshotDesk(
        store=store,
        validator=default_weighted_partition_plan_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def probe_weighted_partition_plan_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-partition-plan-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_partition_plan_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83997.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83997.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_weighted_partition_plan_snapshot_code(code: str) -> str:
    """Puts a weighted partition plan snapshot code in its canonical WPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPPS-"):
        return clean
    return f"WPPS-{clean.replace(' ', '-')}"


def summarize_global_dead_letter_preferences_for_snapshot(
    items: list[GlobalDeadLetterPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_weighted_partition_plan_snapshots_from_preference(
    items: list[GlobalDeadLetterPreference],
) -> list[WeightedPartitionPlanSnapshot]:
    out: list[WeightedPartitionPlanSnapshot] = []
    for item in items:
        derived = new_weighted_partition_plan_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_weighted_partition_plan_snapshot(item: WeightedPartitionPlanSnapshot) -> str:
    return default_dead_letter_segment_bucket(item.weighted_exposure())
