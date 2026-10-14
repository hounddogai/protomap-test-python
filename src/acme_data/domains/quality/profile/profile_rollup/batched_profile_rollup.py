"""Batched profile rollups: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_manifest.scheduled_incident_allocation import (
    ScheduledIncidentAllocation,
)
from acme_data.domains.quality.incident.incident_manifest.weighted_incident_reservation import (
    weighted_incident_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BatchedProfileRollupStatus(StrEnum):
    """Where a batched profile rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedProfileRollup:
    """A batched profile rollup. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    sample_rate: float
    limit: int
    created_at: int
    accuracy: float
    priority: int
    drift: float
    maximum: float
    status: BatchedProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedProfileRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedProfileRollupStatus) -> bool:
        match self.status:
            case BatchedProfileRollupStatus.PROPOSED:
                match next_:
                    case BatchedProfileRollupStatus.APPROVED:
                        return True
                return False
            case BatchedProfileRollupStatus.APPROVED:
                match next_:
                    case BatchedProfileRollupStatus.WITHDRAWN:
                        return True
                return False
            case BatchedProfileRollupStatus.REJECTED:
                return next_ == BatchedProfileRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'batched profile rollup'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.maximum * self.accuracy, 2)

    def copy(self) -> BatchedProfileRollup:
        return BatchedProfileRollup(
            code=self.code,
            name=self.name,
            margin=self.margin,
            sample_rate=self.sample_rate,
            limit=self.limit,
            created_at=self.created_at,
            accuracy=self.accuracy,
            priority=self.priority,
            drift=self.drift,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_profile_rollup(code: str, name: str) -> BatchedProfileRollup:
    """Starts a batched profile rollup in status proposed."""
    return BatchedProfileRollup(
        code=code,
        name=name,
        margin=0.0,
        sample_rate=0.0,
        limit=0,
        created_at=0,
        accuracy=0.0,
        priority=0,
        drift=0.0,
        maximum=0.0,
        status=BatchedProfileRollupStatus.PROPOSED,
    )


class BatchedProfileRollupRule(Protocol):
    """A rule a batched profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: BatchedProfileRollup) -> list[str]: ...


@dataclass
class BatchedProfileRollupRequiredNameRule:
    message: str

    def check(self, item: BatchedProfileRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedProfileRollupCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedProfileRollup) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class BatchedProfileRollupCodeLengthRule:
    max_length: int

    def check(self, item: BatchedProfileRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedProfileRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedProfileRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class BatchedProfileRollupValidator:
    """Runs every rule of a batched profile rollup."""

    rules: list[BatchedProfileRollupRule]

    def validate(self, item: BatchedProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_profile_rollup_validator() -> BatchedProfileRollupValidator:
    return BatchedProfileRollupValidator(
        rules=[BatchedProfileRollupRequiredNameRule(message="batched profile rollup needs this field"), BatchedProfileRollupCreatedAtRangeRule(min=16, max=86400), BatchedProfileRollupCodeLengthRule(max_length=16), BatchedProfileRollupAllowedNameRule(allowed=["scheduled", "batched"])],
    )


class BatchedProfileRollupStore(Protocol):
    """Keeps batched profile rollups by code."""

    def find(self, code: str) -> BatchedProfileRollup | None: ...

    def save(self, item: BatchedProfileRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedProfileRollup]: ...


@dataclass
class MemoryBatchedProfileRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedProfileRollup]
    order: list[str]

    def find(self, code: str) -> BatchedProfileRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedProfileRollup) -> None:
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

    def list(self) -> list[BatchedProfileRollup]:
        out: list[BatchedProfileRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_profile_rollup_store() -> BatchedProfileRollupStore:
    return MemoryBatchedProfileRollupStore(items={}, order=[])


@dataclass
class CachedBatchedProfileRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedProfileRollupStore
    entries: dict[str, BatchedProfileRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedProfileRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedProfileRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedProfileRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedProfileRollup]:
        return self.inner.list()


def new_cached_batched_profile_rollup_store(
    inner: MemoryBatchedProfileRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedProfileRollupStore:
    return CachedBatchedProfileRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedProfileRollupQuery:
    """Selects batched profile rollups. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedProfileRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedProfileRollup]) -> list[BatchedProfileRollup]:
        matched: list[BatchedProfileRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_profile_rollups(
    store: BatchedProfileRollupStore,
    query: BatchedProfileRollupQuery,
) -> list[BatchedProfileRollup]:
    return query.apply(store.list())


class BatchedProfileRollupModifier(Protocol):
    """One step of the batched profile rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedProfileRollup, value: float) -> float: ...


@dataclass
class BatchedProfileRollupDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: BatchedProfileRollup, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapBatchedProfileRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedProfileRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedProfileRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedProfileRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedProfileRollupEngine:
    """Runs the batched profile rollup steps in order and keeps a trace of each."""

    steps: list[BatchedProfileRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedProfileRollup) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[BatchedProfileRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_profile_rollup_engine() -> BatchedProfileRollupEngine:
    return BatchedProfileRollupEngine(
        steps=[BatchedProfileRollupDriftOffsetAdjuster(weight=0.54), CapBatchedProfileRollupAdjuster(cap=37429.0), PercentBatchedProfileRollupAdjuster(percent=-21.4)],
        trace=[],
        floor=1.9,
        ceiling=38614.1,
    )


@dataclass
class BatchedProfileRollupManager:
    """Moves batched profile rollups through their life cycle and keeps a journal of what it did."""

    store: BatchedProfileRollupStore
    validator: BatchedProfileRollupValidator
    clock: Clock
    journal: list[str]
    engine: BatchedProfileRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched profile rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedProfileRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched profile rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedProfileRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched profile rollup {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_profile_rollup_manager(
    store: BatchedProfileRollupStore,
    clock: Clock,
) -> BatchedProfileRollupManager:
    return BatchedProfileRollupManager(
        store=store,
        validator=default_batched_profile_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_profile_rollup_engine(),
    )


def batched_profile_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_batched_profile_rollup_code(code: str) -> str:
    """Puts a batched profile rollup code in its canonical BPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BPR-"):
        return clean
    return f"BPR-{clean.replace(' ', '-')}"


def batched_profile_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99401.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99401.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_profile_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_incident_allocations_for_rollup(
    items: list[ScheduledIncidentAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_batched_profile_rollups_from_allocation(
    items: list[ScheduledIncidentAllocation],
) -> list[BatchedProfileRollup]:
    out: list[BatchedProfileRollup] = []
    for item in items:
        derived = new_batched_profile_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_batched_profile_rollup(item: BatchedProfileRollup) -> str:
    return weighted_incident_reservation_bucket(item.projected_exposure())
