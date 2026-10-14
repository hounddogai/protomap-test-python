"""Batched replay thresholds: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class BatchedReplayThresholdStatus(StrEnum):
    """Where a batched replay threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedReplayThreshold:
    """One batched replay threshold, with what the planners need to act on it."""

    code: str
    label: str
    window_days: int
    null_ratio: float
    external_ref: str
    expires_at: int
    ratio: float
    version: int
    starts_at: int
    partition: str
    status: BatchedReplayThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedReplayThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedReplayThresholdStatus) -> bool:
        match self.status:
            case BatchedReplayThresholdStatus.IDLE:
                return next_ == BatchedReplayThresholdStatus.STOPPED
            case BatchedReplayThresholdStatus.WARMING:
                match next_:
                    case BatchedReplayThresholdStatus.READY | BatchedReplayThresholdStatus.STOPPED:
                        return True
                return False
            case BatchedReplayThresholdStatus.READY:
                match next_:
                    case BatchedReplayThresholdStatus.DRAINING:
                        return True
                return False
            case BatchedReplayThresholdStatus.DRAINING:
                match next_:
                    case BatchedReplayThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedReplayThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched replay threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) * float(self.window_days), 2)

    def copy(self) -> BatchedReplayThreshold:
        return BatchedReplayThreshold(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            ratio=self.ratio,
            version=self.version,
            starts_at=self.starts_at,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_replay_threshold(code: str, label: str) -> BatchedReplayThreshold:
    """Starts a batched replay threshold in status idle."""
    return BatchedReplayThreshold(
        code=code,
        label=label,
        window_days=0,
        null_ratio=0.0,
        external_ref="",
        expires_at=0,
        ratio=0.0,
        version=0,
        starts_at=0,
        partition="",
        status=BatchedReplayThresholdStatus.IDLE,
    )


class BatchedReplayThresholdRule(Protocol):
    """A rule a batched replay threshold must pass. Check returns its problems, or none."""

    def check(self, item: BatchedReplayThreshold) -> list[str]: ...


@dataclass
class BatchedReplayThresholdLabelLengthRule:
    max_length: int

    def check(self, item: BatchedReplayThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedReplayThresholdAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: BatchedReplayThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is above maximum"]
        return []


@dataclass
class BatchedReplayThresholdRequiredExternalRefRule:
    message: str

    def check(self, item: BatchedReplayThreshold) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedReplayThresholdValidator:
    """Runs every rule of a batched replay threshold."""

    rules: list[BatchedReplayThresholdRule]

    def validate(self, item: BatchedReplayThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedReplayThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedReplayThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_replay_threshold_validator() -> BatchedReplayThresholdValidator:
    return BatchedReplayThresholdValidator(
        rules=[BatchedReplayThresholdLabelLengthRule(max_length=16), BatchedReplayThresholdAllowedPartitionRule(allowed=["global", "rolling", "fallback"]), BatchedReplayThresholdRequiredExternalRefRule(message="batched replay threshold needs this field")],
    )


class BatchedReplayThresholdStore(Protocol):
    """Keeps batched replay thresholds by code."""

    def find(self, code: str) -> BatchedReplayThreshold | None: ...

    def save(self, item: BatchedReplayThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedReplayThreshold]: ...


@dataclass
class MemoryBatchedReplayThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedReplayThreshold]
    order: list[str]

    def find(self, code: str) -> BatchedReplayThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedReplayThreshold) -> None:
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

    def list(self) -> list[BatchedReplayThreshold]:
        out: list[BatchedReplayThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_replay_threshold_store() -> BatchedReplayThresholdStore:
    return MemoryBatchedReplayThresholdStore(items={}, order=[])


@dataclass
class CachedBatchedReplayThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedReplayThresholdStore
    entries: dict[str, BatchedReplayThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedReplayThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedReplayThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedReplayThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedReplayThreshold]:
        return self.inner.list()


def new_cached_batched_replay_threshold_store(
    inner: MemoryBatchedReplayThresholdStore,
    ttl: int,
    clock: Clock,
) -> BatchedReplayThresholdStore:
    return CachedBatchedReplayThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedReplayThresholdQuery:
    """Selects batched replay thresholds. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedReplayThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedReplayThreshold]) -> list[BatchedReplayThreshold]:
        matched: list[BatchedReplayThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_replay_thresholds(
    store: BatchedReplayThresholdStore,
    query: BatchedReplayThresholdQuery,
) -> list[BatchedReplayThreshold]:
    return query.apply(store.list())


class BatchedReplayThresholdModifier(Protocol):
    """One step of the batched replay threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedReplayThreshold, value: float) -> float: ...


@dataclass
class MinimumBatchedReplayThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedReplayThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedReplayThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedReplayThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedReplayThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedReplayThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedReplayThresholdEngine:
    """Runs the batched replay threshold steps in order and keeps a trace of each."""

    steps: list[BatchedReplayThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedReplayThreshold) -> float:
        current = item.weighted_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedReplayThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_replay_threshold_engine(flags: Registry) -> BatchedReplayThresholdEngine:
    return BatchedReplayThresholdEngine(
        steps=[MinimumBatchedReplayThresholdAdjuster(minimum=7.6), PercentBatchedReplayThresholdAdjuster(percent=0.9), FlaggedBatchedReplayThresholdAdjuster(flags=flags, flag="batched-replay-threshold-default", percent=-7.9)],
        trace=[],
        floor=2.0,
        ceiling=55981.8,
    )


@dataclass
class BatchedReplayThresholdManager:
    """Moves batched replay thresholds through their life cycle and keeps a journal of what it did."""

    store: BatchedReplayThresholdStore
    validator: BatchedReplayThresholdValidator
    clock: Clock
    journal: list[str]
    engine: BatchedReplayThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedReplayThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedReplayThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_replay_threshold_manager(
    store: BatchedReplayThresholdStore,
    clock: Clock,
    flags: Registry,
) -> BatchedReplayThresholdManager:
    return BatchedReplayThresholdManager(
        store=store,
        validator=default_batched_replay_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_replay_threshold_engine(flags),
    )


def batched_replay_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31875.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31875.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_replay_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def batched_replay_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
