"""Idle cluster baselines: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterBaselineStatus(StrEnum):
    """Where a idle cluster baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterBaseline:
    """The record of a idle cluster baseline and its current status."""

    code: str
    title: str
    tags: list[str]
    weight: float
    active: bool
    partition: str
    version: int
    batch_size: int
    window_days: int
    maximum: float
    accuracy: float
    status: IdleClusterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterBaselineStatus) -> bool:
        match self.status:
            case IdleClusterBaselineStatus.NEW:
                return next_ == IdleClusterBaselineStatus.RUNNING or next_ == IdleClusterBaselineStatus.DONE
            case IdleClusterBaselineStatus.QUEUED:
                match next_:
                    case IdleClusterBaselineStatus.RUNNING | IdleClusterBaselineStatus.DONE:
                        return True
                return False
            case IdleClusterBaselineStatus.RUNNING:
                return next_ == IdleClusterBaselineStatus.DONE or next_ == IdleClusterBaselineStatus.FAILED
            case IdleClusterBaselineStatus.DONE:
                match next_:
                    case IdleClusterBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'idle cluster baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.batch_size) - self.weight, 2)

    def copy(self) -> IdleClusterBaseline:
        return IdleClusterBaseline(
            code=self.code,
            title=self.title,
            tags=self.tags,
            weight=self.weight,
            active=self.active,
            partition=self.partition,
            version=self.version,
            batch_size=self.batch_size,
            window_days=self.window_days,
            maximum=self.maximum,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_baseline(code: str, title: str) -> IdleClusterBaseline:
    """Starts a idle cluster baseline in status new."""
    return IdleClusterBaseline(
        code=code,
        title=title,
        tags=[],
        weight=0.0,
        active=False,
        partition="",
        version=0,
        batch_size=0,
        window_days=0,
        maximum=0.0,
        accuracy=0.0,
        status=IdleClusterBaselineStatus.NEW,
    )


class IdleClusterBaselineRule(Protocol):
    """A rule a idle cluster baseline must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterBaseline) -> list[str]: ...


@dataclass
class IdleClusterBaselinePartitionLengthRule:
    max_length: int

    def check(self, item: IdleClusterBaseline) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterBaselineRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterBaselineCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterBaselineBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterBaseline) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterBaselineActiveGuardRule:
    limit: float

    def check(self, item: IdleClusterBaseline) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class IdleClusterBaselineValidator:
    """Runs every rule of a idle cluster baseline."""

    rules: list[IdleClusterBaselineRule]

    def validate(self, item: IdleClusterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_baseline_validator() -> IdleClusterBaselineValidator:
    return IdleClusterBaselineValidator(
        rules=[IdleClusterBaselinePartitionLengthRule(max_length=80), IdleClusterBaselineRequiredCodeRule(message="idle cluster baseline needs this field"), IdleClusterBaselineCodeLengthRule(max_length=3600), IdleClusterBaselineBatchSizeRangeRule(min=64, max=80), IdleClusterBaselineActiveGuardRule(limit=5.9)],
    )


class IdleClusterBaselineStore(Protocol):
    """Keeps idle cluster baselines by code."""

    def find(self, code: str) -> IdleClusterBaseline | None: ...

    def save(self, item: IdleClusterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterBaseline]: ...


@dataclass
class MemoryIdleClusterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterBaseline]
    order: list[str]

    def find(self, code: str) -> IdleClusterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterBaseline) -> None:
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

    def list(self) -> list[IdleClusterBaseline]:
        out: list[IdleClusterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_baseline_store() -> IdleClusterBaselineStore:
    return MemoryIdleClusterBaselineStore(items={}, order=[])


@dataclass
class CachedIdleClusterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterBaselineStore
    entries: dict[str, IdleClusterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterBaseline]:
        return self.inner.list()


def new_cached_idle_cluster_baseline_store(
    inner: MemoryIdleClusterBaselineStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterBaselineStore:
    return CachedIdleClusterBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterBaselineQuery:
    """Selects idle cluster baselines. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterBaseline]) -> list[IdleClusterBaseline]:
        matched: list[IdleClusterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_baselines(
    store: IdleClusterBaselineStore,
    query: IdleClusterBaselineQuery,
) -> list[IdleClusterBaseline]:
    return query.apply(store.list())


@dataclass
class IdleClusterBaselineCoordinator:
    """Moves idle cluster baselines through their life cycle and keeps a journal of what it did."""

    store: IdleClusterBaselineStore
    validator: IdleClusterBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_idle_cluster_baseline_coordinator(
    store: IdleClusterBaselineStore,
    clock: Clock,
) -> IdleClusterBaselineCoordinator:
    return IdleClusterBaselineCoordinator(
        store=store,
        validator=default_idle_cluster_baseline_validator(),
        clock=clock,
        journal=[],
    )


def idle_cluster_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def idle_cluster_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_idle_cluster_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
