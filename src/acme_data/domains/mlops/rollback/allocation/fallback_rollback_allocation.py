"""Fallback rollback allocations: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.run_review.batched_training_run_batch import (
    BatchedTrainingRunBatch,
    normalize_batched_training_run_batch_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackRollbackAllocationStatus(StrEnum):
    """Where a fallback rollback allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackRollbackAllocation:
    """A fallback rollback allocation as the rollback team keeps it."""

    code: str
    title: str
    minimum: float
    dataset_id: str
    channel: str
    threshold: float
    ceiling: float
    updated_at: int
    drift: float
    status: FallbackRollbackAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackAllocationStatus) -> bool:
        match self.status:
            case FallbackRollbackAllocationStatus.PLANNED:
                return next_ == FallbackRollbackAllocationStatus.SCHEDULED or next_ == FallbackRollbackAllocationStatus.CANCELLED
            case FallbackRollbackAllocationStatus.SCHEDULED:
                match next_:
                    case FallbackRollbackAllocationStatus.COMPLETED:
                        return True
                return False
            case FallbackRollbackAllocationStatus.IN_PROGRESS:
                match next_:
                    case FallbackRollbackAllocationStatus.COMPLETED:
                        return True
                return False
            case FallbackRollbackAllocationStatus.COMPLETED:
                match next_:
                    case FallbackRollbackAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRollbackAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.updated_at) + self.ceiling, 2)

    def copy(self) -> FallbackRollbackAllocation:
        return FallbackRollbackAllocation(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            channel=self.channel,
            threshold=self.threshold,
            ceiling=self.ceiling,
            updated_at=self.updated_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_rollback_allocation(code: str, title: str) -> FallbackRollbackAllocation:
    """Starts a fallback rollback allocation in status planned."""
    return FallbackRollbackAllocation(
        code=code,
        title=title,
        minimum=0.0,
        dataset_id="",
        channel="",
        threshold=0.0,
        ceiling=0.0,
        updated_at=0,
        drift=0.0,
        status=FallbackRollbackAllocationStatus.PLANNED,
    )


class FallbackRollbackAllocationRule(Protocol):
    """A rule a fallback rollback allocation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackAllocation) -> list[str]: ...


@dataclass
class FallbackRollbackAllocationCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackRollbackAllocation) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class FallbackRollbackAllocationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRollbackAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRollbackAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackAllocationTitleLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackAllocationRequiredCodeRule:
    message: str

    def check(self, item: FallbackRollbackAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRollbackAllocationValidator:
    """Runs every rule of a fallback rollback allocation."""

    rules: list[FallbackRollbackAllocationRule]

    def validate(self, item: FallbackRollbackAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackRollbackAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_allocation_validator() -> FallbackRollbackAllocationValidator:
    return FallbackRollbackAllocationValidator(
        rules=[FallbackRollbackAllocationCeilingRangeRule(min=0.4, max=4185.2), FallbackRollbackAllocationCodePrefixRule(prefix="X"), FallbackRollbackAllocationDatasetIdLengthRule(max_length=255), FallbackRollbackAllocationTitleLengthRule(max_length=3600), FallbackRollbackAllocationRequiredCodeRule(message="fallback rollback allocation needs a value")],
    )


class FallbackRollbackAllocationStore(Protocol):
    """Keeps fallback rollback allocations by code."""

    def find(self, code: str) -> FallbackRollbackAllocation | None: ...

    def save(self, item: FallbackRollbackAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackRollbackAllocation]: ...


@dataclass
class MemoryFallbackRollbackAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackRollbackAllocation]
    order: list[str]

    def find(self, code: str) -> FallbackRollbackAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackRollbackAllocation) -> None:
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

    def list(self) -> list[FallbackRollbackAllocation]:
        out: list[FallbackRollbackAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_rollback_allocation_store() -> FallbackRollbackAllocationStore:
    return MemoryFallbackRollbackAllocationStore(items={}, order=[])


@dataclass
class CachedFallbackRollbackAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackRollbackAllocationStore
    entries: dict[str, FallbackRollbackAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackRollbackAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackRollbackAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackRollbackAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackRollbackAllocation]:
        return self.inner.list()


def new_cached_fallback_rollback_allocation_store(
    inner: MemoryFallbackRollbackAllocationStore,
    ttl: int,
    clock: Clock,
) -> FallbackRollbackAllocationStore:
    return CachedFallbackRollbackAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackRollbackAllocationQuery:
    """Selects fallback rollback allocations. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackRollbackAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackRollbackAllocation]) -> list[FallbackRollbackAllocation]:
        matched: list[FallbackRollbackAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_rollback_allocations(
    store: FallbackRollbackAllocationStore,
    query: FallbackRollbackAllocationQuery,
) -> list[FallbackRollbackAllocation]:
    return query.apply(store.list())


class FallbackRollbackAllocationStep(Protocol):
    """One step of the fallback rollback allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float: ...


@dataclass
class FlaggedFallbackRollbackAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackRollbackAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackRollbackAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackRollbackAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackRollbackAllocationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ChannelFallbackRollbackAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackRollbackAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackRollbackAllocationEngine:
    """Runs the fallback rollback allocation steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackRollbackAllocation) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRollbackAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_rollback_allocation_engine(flags: Registry) -> FallbackRollbackAllocationEngine:
    return FallbackRollbackAllocationEngine(
        steps=[FlaggedFallbackRollbackAllocationAdjuster(flags=flags, flag="fallback-rollback-allocation-primary", percent=-4.8), CapFallbackRollbackAllocationAdjuster(cap=19448.0), RoundingFallbackRollbackAllocationAdjuster(step=0.5), MinimumFallbackRollbackAllocationAdjuster(minimum=30.5), FallbackRollbackAllocationCeilingOffsetAdjuster(weight=0.55), ChannelFallbackRollbackAllocationAdjuster(factors={"retail": 1.01, "central": 0.96, "east": 0.74})],
        trace=[],
        floor=1.2,
        ceiling=79950.2,
    )


@dataclass
class FallbackRollbackAllocationDesk:
    """Moves fallback rollback allocations through their life cycle and keeps a journal of what it did."""

    store: FallbackRollbackAllocationStore
    validator: FallbackRollbackAllocationValidator
    clock: Clock
    journal: list[str]
    engine: FallbackRollbackAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackRollbackAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackRollbackAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback rollback allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_rollback_allocation_desk(
    store: FallbackRollbackAllocationStore,
    clock: Clock,
    flags: Registry,
) -> FallbackRollbackAllocationDesk:
    return FallbackRollbackAllocationDesk(
        store=store,
        validator=default_fallback_rollback_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_rollback_allocation_engine(flags),
    )


def normalize_fallback_rollback_allocation_code(code: str) -> str:
    """Puts a fallback rollback allocation code in its canonical FRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRA-"):
        return clean
    return f"FRA-{clean.replace(' ', '-')}"


def fallback_rollback_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_fallback_rollback_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rollback-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_training_run_batches_for_allocation(items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_rollback_allocations_from_batch(
    items: list[BatchedTrainingRunBatch],
) -> list[FallbackRollbackAllocation]:
    out: list[FallbackRollbackAllocation] = []
    for item in items:
        derived = new_fallback_rollback_allocation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_fallback_rollback_allocation(item: FallbackRollbackAllocation) -> str:
    return normalize_batched_training_run_batch_code(item.code)
