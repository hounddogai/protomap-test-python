"""Capped consumer lag checkpoints: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedConsumerLagCheckpointStatus(StrEnum):
    """Where a capped consumer lag checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedConsumerLagCheckpoint:
    """A capped consumer lag checkpoint as the consumer lag team keeps it."""

    code: str
    name: str
    floor_value: float
    null_ratio: float
    archived: bool
    revision: int
    status: CappedConsumerLagCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedConsumerLagCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedConsumerLagCheckpointStatus) -> bool:
        match self.status:
            case CappedConsumerLagCheckpointStatus.PLANNED:
                match next_:
                    case CappedConsumerLagCheckpointStatus.SCHEDULED | CappedConsumerLagCheckpointStatus.CANCELLED:
                        return True
                return False
            case CappedConsumerLagCheckpointStatus.SCHEDULED:
                return next_ == CappedConsumerLagCheckpointStatus.IN_PROGRESS or next_ == CappedConsumerLagCheckpointStatus.COMPLETED
            case CappedConsumerLagCheckpointStatus.IN_PROGRESS:
                match next_:
                    case CappedConsumerLagCheckpointStatus.CANCELLED:
                        return True
                return False
            case CappedConsumerLagCheckpointStatus.COMPLETED:
                return next_ == CappedConsumerLagCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: CappedConsumerLagCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped consumer lag checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> CappedConsumerLagCheckpoint:
        return CappedConsumerLagCheckpoint(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            null_ratio=self.null_ratio,
            archived=self.archived,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_consumer_lag_checkpoint(code: str, name: str) -> CappedConsumerLagCheckpoint:
    """Starts a capped consumer lag checkpoint in status planned."""
    return CappedConsumerLagCheckpoint(
        code=code,
        name=name,
        floor_value=0.0,
        null_ratio=0.0,
        archived=False,
        revision=0,
        status=CappedConsumerLagCheckpointStatus.PLANNED,
    )


class CappedConsumerLagCheckpointRule(Protocol):
    """A rule a capped consumer lag checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedConsumerLagCheckpoint) -> list[str]: ...


@dataclass
class CappedConsumerLagCheckpointRequiredNameRule:
    message: str

    def check(self, item: CappedConsumerLagCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedConsumerLagCheckpointNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedConsumerLagCheckpoint) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class CappedConsumerLagCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CappedConsumerLagCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedConsumerLagCheckpointRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CappedConsumerLagCheckpoint) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CappedConsumerLagCheckpointValidator:
    """Runs every rule of a capped consumer lag checkpoint."""

    rules: list[CappedConsumerLagCheckpointRule]

    def validate(self, item: CappedConsumerLagCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedConsumerLagCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedConsumerLagCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_consumer_lag_checkpoint_validator() -> CappedConsumerLagCheckpointValidator:
    return CappedConsumerLagCheckpointValidator(
        rules=[CappedConsumerLagCheckpointRequiredNameRule(message="capped consumer lag checkpoint needs a value"), CappedConsumerLagCheckpointNullRatioRangeRule(min=7.0, max=587.0), CappedConsumerLagCheckpointCodeLengthRule(max_length=86400), CappedConsumerLagCheckpointRevisionRangeRule(min=80, max=3600)],
    )


class CappedConsumerLagCheckpointStore(Protocol):
    """Keeps capped consumer lag checkpoints by code."""

    def find(self, code: str) -> CappedConsumerLagCheckpoint | None: ...

    def save(self, item: CappedConsumerLagCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedConsumerLagCheckpoint]: ...


@dataclass
class MemoryCappedConsumerLagCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedConsumerLagCheckpoint]
    order: list[str]

    def find(self, code: str) -> CappedConsumerLagCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedConsumerLagCheckpoint) -> None:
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

    def list(self) -> list[CappedConsumerLagCheckpoint]:
        out: list[CappedConsumerLagCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_consumer_lag_checkpoint_store() -> CappedConsumerLagCheckpointStore:
    return MemoryCappedConsumerLagCheckpointStore(items={}, order=[])


@dataclass
class CachedCappedConsumerLagCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedConsumerLagCheckpointStore
    entries: dict[str, CappedConsumerLagCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedConsumerLagCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedConsumerLagCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedConsumerLagCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedConsumerLagCheckpoint]:
        return self.inner.list()


def new_cached_capped_consumer_lag_checkpoint_store(
    inner: MemoryCappedConsumerLagCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CappedConsumerLagCheckpointStore:
    return CachedCappedConsumerLagCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedConsumerLagCheckpointQuery:
    """Selects capped consumer lag checkpoints. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedConsumerLagCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedConsumerLagCheckpoint]) -> list[CappedConsumerLagCheckpoint]:
        matched: list[CappedConsumerLagCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_consumer_lag_checkpoints(
    store: CappedConsumerLagCheckpointStore,
    query: CappedConsumerLagCheckpointQuery,
) -> list[CappedConsumerLagCheckpoint]:
    return query.apply(store.list())


def capped_consumer_lag_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90317.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90317.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_consumer_lag_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_capped_consumer_lag_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-consumer-lag-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_consumer_lag_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
