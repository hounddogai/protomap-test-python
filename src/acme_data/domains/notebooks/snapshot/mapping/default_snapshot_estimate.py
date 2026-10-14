"""Default snapshot estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultSnapshotEstimateStatus(StrEnum):
    """Where a default snapshot estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultSnapshotEstimate:
    """The record of a default snapshot estimate and its current status."""

    code: str
    name: str
    bytes_scanned: int
    revision: int
    partition: str
    created_at: int
    sample_rate: float
    title: str
    minimum: float
    discount: float
    status: DefaultSnapshotEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotEstimateStatus) -> bool:
        match self.status:
            case DefaultSnapshotEstimateStatus.PLANNED:
                return next_ == DefaultSnapshotEstimateStatus.SCHEDULED or next_ == DefaultSnapshotEstimateStatus.CANCELLED
            case DefaultSnapshotEstimateStatus.SCHEDULED:
                match next_:
                    case DefaultSnapshotEstimateStatus.IN_PROGRESS:
                        return True
                return False
            case DefaultSnapshotEstimateStatus.IN_PROGRESS:
                return next_ == DefaultSnapshotEstimateStatus.COMPLETED
            case DefaultSnapshotEstimateStatus.COMPLETED:
                match next_:
                    case DefaultSnapshotEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSnapshotEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'default snapshot estimate'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.revision) - self.sample_rate, 2)

    def copy(self) -> DefaultSnapshotEstimate:
        return DefaultSnapshotEstimate(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            partition=self.partition,
            created_at=self.created_at,
            sample_rate=self.sample_rate,
            title=self.title,
            minimum=self.minimum,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_snapshot_estimate(code: str, name: str) -> DefaultSnapshotEstimate:
    """Starts a default snapshot estimate in status planned."""
    return DefaultSnapshotEstimate(
        code=code,
        name=name,
        bytes_scanned=0,
        revision=0,
        partition="",
        created_at=0,
        sample_rate=0.0,
        title="",
        minimum=0.0,
        discount=0.0,
        status=DefaultSnapshotEstimateStatus.PLANNED,
    )


class DefaultSnapshotEstimateRule(Protocol):
    """A rule a default snapshot estimate must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotEstimate) -> list[str]: ...


@dataclass
class DefaultSnapshotEstimateNameLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotEstimateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotEstimateRequiredNameRule:
    message: str

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotEstimatePartitionLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotEstimateRequiredPartitionRule:
    message: str

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotEstimateRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotEstimate) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotEstimateValidator:
    """Runs every rule of a default snapshot estimate."""

    rules: list[DefaultSnapshotEstimateRule]

    def validate(self, item: DefaultSnapshotEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSnapshotEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_estimate_validator() -> DefaultSnapshotEstimateValidator:
    return DefaultSnapshotEstimateValidator(
        rules=[DefaultSnapshotEstimateNameLengthRule(max_length=86400), DefaultSnapshotEstimateBytesScannedRangeRule(min=80, max=3600), DefaultSnapshotEstimateRequiredNameRule(message="default snapshot estimate needs a value"), DefaultSnapshotEstimatePartitionLengthRule(max_length=16), DefaultSnapshotEstimateRequiredPartitionRule(message="default snapshot estimate needs a value"), DefaultSnapshotEstimateRevisionRangeRule(min=120, max=1000)],
    )


class DefaultSnapshotEstimateStore(Protocol):
    """Keeps default snapshot estimates by code."""

    def find(self, code: str) -> DefaultSnapshotEstimate | None: ...

    def save(self, item: DefaultSnapshotEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSnapshotEstimate]: ...


@dataclass
class MemoryDefaultSnapshotEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSnapshotEstimate]
    order: list[str]

    def find(self, code: str) -> DefaultSnapshotEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSnapshotEstimate) -> None:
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

    def list(self) -> list[DefaultSnapshotEstimate]:
        out: list[DefaultSnapshotEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_snapshot_estimate_store() -> DefaultSnapshotEstimateStore:
    return MemoryDefaultSnapshotEstimateStore(items={}, order=[])


@dataclass
class CachedDefaultSnapshotEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSnapshotEstimateStore
    entries: dict[str, DefaultSnapshotEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSnapshotEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSnapshotEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSnapshotEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSnapshotEstimate]:
        return self.inner.list()


def new_cached_default_snapshot_estimate_store(
    inner: MemoryDefaultSnapshotEstimateStore,
    ttl: int,
    clock: Clock,
) -> DefaultSnapshotEstimateStore:
    return CachedDefaultSnapshotEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSnapshotEstimateQuery:
    """Selects default snapshot estimates. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSnapshotEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSnapshotEstimate]) -> list[DefaultSnapshotEstimate]:
        matched: list[DefaultSnapshotEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_snapshot_estimates(
    store: DefaultSnapshotEstimateStore,
    query: DefaultSnapshotEstimateQuery,
) -> list[DefaultSnapshotEstimate]:
    return query.apply(store.list())


@dataclass
class DefaultSnapshotEstimateManager:
    """Moves default snapshot estimates through their life cycle and keeps a journal of what it did."""

    store: DefaultSnapshotEstimateStore
    validator: DefaultSnapshotEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSnapshotEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default snapshot estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSnapshotEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_snapshot_estimate_manager(
    store: DefaultSnapshotEstimateStore,
    clock: Clock,
) -> DefaultSnapshotEstimateManager:
    return DefaultSnapshotEstimateManager(
        store=store,
        validator=default_default_snapshot_estimate_validator(),
        clock=clock,
        journal=[],
    )


def default_snapshot_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_default_snapshot_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_snapshot_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_default_snapshot_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-snapshot-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
