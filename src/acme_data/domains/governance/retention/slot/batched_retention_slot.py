"""Batched retention slots: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.variance.manual_masking_rule_variance import (
    ManualMaskingRuleVariance,
)
from acme_data.domains.governance.masking_rule.variance.masking_rule_target import (
    normalize_masking_rule_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedRetentionSlotStatus(StrEnum):
    """Where a batched retention slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedRetentionSlot:
    """A batched retention slot. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    weight: float
    partition: str
    discount: float
    ends_at: int
    country: str
    status: BatchedRetentionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRetentionSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedRetentionSlotStatus) -> bool:
        match self.status:
            case BatchedRetentionSlotStatus.NEW:
                match next_:
                    case BatchedRetentionSlotStatus.QUEUED:
                        return True
                return False
            case BatchedRetentionSlotStatus.QUEUED:
                match next_:
                    case BatchedRetentionSlotStatus.RUNNING | BatchedRetentionSlotStatus.DONE:
                        return True
                return False
            case BatchedRetentionSlotStatus.RUNNING:
                match next_:
                    case BatchedRetentionSlotStatus.DONE | BatchedRetentionSlotStatus.FAILED:
                        return True
                return False
            case BatchedRetentionSlotStatus.DONE:
                return next_ == BatchedRetentionSlotStatus.FAILED
        return False

    def move_to(self, next_: BatchedRetentionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched retention slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(self.weight + float(self.ends_at), 2)

    def copy(self) -> BatchedRetentionSlot:
        return BatchedRetentionSlot(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            weight=self.weight,
            partition=self.partition,
            discount=self.discount,
            ends_at=self.ends_at,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_retention_slot(code: str, name: str) -> BatchedRetentionSlot:
    """Starts a batched retention slot in status new."""
    return BatchedRetentionSlot(
        code=code,
        name=name,
        dataset_id="",
        weight=0.0,
        partition="",
        discount=0.0,
        ends_at=0,
        country="",
        status=BatchedRetentionSlotStatus.NEW,
    )


class BatchedRetentionSlotRule(Protocol):
    """A rule a batched retention slot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRetentionSlot) -> list[str]: ...


@dataclass
class BatchedRetentionSlotRequiredNameRule:
    message: str

    def check(self, item: BatchedRetentionSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionSlotWeightRangeRule:
    min: float
    max: float

    def check(self, item: BatchedRetentionSlot) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRetentionSlotRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedRetentionSlot) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionSlotRequiredPartitionRule:
    message: str

    def check(self, item: BatchedRetentionSlot) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRetentionSlotAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: BatchedRetentionSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is duplicated"]
        return []


@dataclass
class BatchedRetentionSlotValidator:
    """Runs every rule of a batched retention slot."""

    rules: list[BatchedRetentionSlotRule]

    def validate(self, item: BatchedRetentionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedRetentionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRetentionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_retention_slot_validator() -> BatchedRetentionSlotValidator:
    return BatchedRetentionSlotValidator(
        rules=[BatchedRetentionSlotRequiredNameRule(message="batched retention slot needs this field"), BatchedRetentionSlotWeightRangeRule(min=4.2, max=682.8), BatchedRetentionSlotRequiredDatasetIdRule(message="batched retention slot needs this field"), BatchedRetentionSlotRequiredPartitionRule(message="batched retention slot needs an entry"), BatchedRetentionSlotAllowedPartitionRule(allowed=["adaptive"])],
    )


class BatchedRetentionSlotStore(Protocol):
    """Keeps batched retention slots by code."""

    def find(self, code: str) -> BatchedRetentionSlot | None: ...

    def save(self, item: BatchedRetentionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRetentionSlot]: ...


@dataclass
class MemoryBatchedRetentionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRetentionSlot]
    order: list[str]

    def find(self, code: str) -> BatchedRetentionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRetentionSlot) -> None:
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

    def list(self) -> list[BatchedRetentionSlot]:
        out: list[BatchedRetentionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_retention_slot_store() -> BatchedRetentionSlotStore:
    return MemoryBatchedRetentionSlotStore(items={}, order=[])


@dataclass
class CachedBatchedRetentionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRetentionSlotStore
    entries: dict[str, BatchedRetentionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRetentionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRetentionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRetentionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRetentionSlot]:
        return self.inner.list()


def new_cached_batched_retention_slot_store(
    inner: MemoryBatchedRetentionSlotStore,
    ttl: int,
    clock: Clock,
) -> BatchedRetentionSlotStore:
    return CachedBatchedRetentionSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRetentionSlotQuery:
    """Selects batched retention slots. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRetentionSlot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRetentionSlot]) -> list[BatchedRetentionSlot]:
        matched: list[BatchedRetentionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_retention_slots(
    store: BatchedRetentionSlotStore,
    query: BatchedRetentionSlotQuery,
) -> list[BatchedRetentionSlot]:
    return query.apply(store.list())


class BatchedRetentionSlotStep(Protocol):
    """One step of the batched retention slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRetentionSlot, value: float) -> float: ...


@dataclass
class RoundingBatchedRetentionSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRetentionSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedRetentionSlotEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: BatchedRetentionSlot, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumBatchedRetentionSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRetentionSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedRetentionSlotEngine:
    """Runs the batched retention slot steps in order and keeps a trace of each."""

    steps: list[BatchedRetentionSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedRetentionSlot) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[BatchedRetentionSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_retention_slot_engine() -> BatchedRetentionSlotEngine:
    return BatchedRetentionSlotEngine(
        steps=[RoundingBatchedRetentionSlotAdjuster(step=0.5), BatchedRetentionSlotEndsAtOffsetAdjuster(weight=1.17), MinimumBatchedRetentionSlotAdjuster(minimum=20.1)],
        trace=[],
        floor=2.8,
        ceiling=10034.2,
    )


@dataclass
class BatchedRetentionSlotCoordinator:
    """Moves batched retention slots through their life cycle and keeps a journal of what it did."""

    store: BatchedRetentionSlotStore
    validator: BatchedRetentionSlotValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRetentionSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRetentionSlotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRetentionSlotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched retention slot {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_retention_slot_coordinator(
    store: BatchedRetentionSlotStore,
    clock: Clock,
) -> BatchedRetentionSlotCoordinator:
    return BatchedRetentionSlotCoordinator(
        store=store,
        validator=default_batched_retention_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_retention_slot_engine(),
    )


def batched_retention_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_retention_slot(score: float) -> str:
    """Names the band a batched retention slot score falls in."""
    if score < 23.6:
        return "high"
    if score < 44.4:
        return "watch"
    if score < 47.7:
        return "ok"
    if score < 79.8:
        return "critical"
    return "minimal"


def merge_batched_retention_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_batched_retention_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-retention-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_masking_rule_variances_for_slot(items: list[ManualMaskingRuleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_batched_retention_slots_from_variance(
    items: list[ManualMaskingRuleVariance],
) -> list[BatchedRetentionSlot]:
    out: list[BatchedRetentionSlot] = []
    for item in items:
        derived = new_batched_retention_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_batched_retention_slot(item: BatchedRetentionSlot) -> str:
    return normalize_masking_rule_target_code(item.code)
