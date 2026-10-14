"""Batched domain segments: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.preference.capped_domain_slot import (
    CappedDomainSlot,
    normalize_capped_domain_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedDomainSegmentStatus(StrEnum):
    """Where a batched domain segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedDomainSegment:
    """The record of a batched domain segment and its current status."""

    code: str
    label: str
    schema_version: int
    duration_minutes: int
    active: bool
    status: BatchedDomainSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDomainSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedDomainSegmentStatus) -> bool:
        match self.status:
            case BatchedDomainSegmentStatus.IDLE:
                match next_:
                    case BatchedDomainSegmentStatus.READY | BatchedDomainSegmentStatus.STOPPED:
                        return True
                return False
            case BatchedDomainSegmentStatus.WARMING:
                return next_ == BatchedDomainSegmentStatus.READY
            case BatchedDomainSegmentStatus.READY:
                match next_:
                    case BatchedDomainSegmentStatus.DRAINING | BatchedDomainSegmentStatus.STOPPED:
                        return True
                return False
            case BatchedDomainSegmentStatus.DRAINING:
                return next_ == BatchedDomainSegmentStatus.STOPPED
        return False

    def move_to(self, next_: BatchedDomainSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched domain segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.schema_version) - float(self.duration_minutes), 2)

    def copy(self) -> BatchedDomainSegment:
        return BatchedDomainSegment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            duration_minutes=self.duration_minutes,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_domain_segment(code: str, label: str) -> BatchedDomainSegment:
    """Starts a batched domain segment in status idle."""
    return BatchedDomainSegment(
        code=code,
        label=label,
        schema_version=0,
        duration_minutes=0,
        active=False,
        status=BatchedDomainSegmentStatus.IDLE,
    )


class BatchedDomainSegmentRule(Protocol):
    """A rule a batched domain segment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDomainSegment) -> list[str]: ...


@dataclass
class BatchedDomainSegmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedDomainSegment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class BatchedDomainSegmentCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDomainSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDomainSegmentLabelLengthRule:
    max_length: int

    def check(self, item: BatchedDomainSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDomainSegmentRequiredLabelRule:
    message: str

    def check(self, item: BatchedDomainSegment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainSegmentValidator:
    """Runs every rule of a batched domain segment."""

    rules: list[BatchedDomainSegmentRule]

    def validate(self, item: BatchedDomainSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedDomainSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDomainSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_domain_segment_validator() -> BatchedDomainSegmentValidator:
    return BatchedDomainSegmentValidator(
        rules=[BatchedDomainSegmentDurationMinutesRangeRule(min=120, max=1000), BatchedDomainSegmentCodeLengthRule(max_length=86400), BatchedDomainSegmentLabelLengthRule(max_length=120), BatchedDomainSegmentRequiredLabelRule(message="batched domain segment needs this field")],
    )


class BatchedDomainSegmentStore(Protocol):
    """Keeps batched domain segments by code."""

    def find(self, code: str) -> BatchedDomainSegment | None: ...

    def save(self, item: BatchedDomainSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDomainSegment]: ...


@dataclass
class MemoryBatchedDomainSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDomainSegment]
    order: list[str]

    def find(self, code: str) -> BatchedDomainSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDomainSegment) -> None:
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

    def list(self) -> list[BatchedDomainSegment]:
        out: list[BatchedDomainSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_domain_segment_store() -> BatchedDomainSegmentStore:
    return MemoryBatchedDomainSegmentStore(items={}, order=[])


@dataclass
class CachedBatchedDomainSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDomainSegmentStore
    entries: dict[str, BatchedDomainSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDomainSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDomainSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDomainSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDomainSegment]:
        return self.inner.list()


def new_cached_batched_domain_segment_store(
    inner: MemoryBatchedDomainSegmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedDomainSegmentStore:
    return CachedBatchedDomainSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDomainSegmentQuery:
    """Selects batched domain segments. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDomainSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDomainSegment]) -> list[BatchedDomainSegment]:
        matched: list[BatchedDomainSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_domain_segments(
    store: BatchedDomainSegmentStore,
    query: BatchedDomainSegmentQuery,
) -> list[BatchedDomainSegment]:
    return query.apply(store.list())


class BatchedDomainSegmentAdjuster(Protocol):
    """One step of the batched domain segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDomainSegment, value: float) -> float: ...


@dataclass
class RoundingBatchedDomainSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedDomainSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedDomainSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedDomainSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedDomainSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedDomainSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBatchedDomainSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedDomainSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedDomainSegmentEngine:
    """Runs the batched domain segment steps in order and keeps a trace of each."""

    steps: list[BatchedDomainSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedDomainSegment) -> float:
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

    def evaluate_all(self, items: list[BatchedDomainSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_domain_segment_engine(flags: Registry) -> BatchedDomainSegmentEngine:
    return BatchedDomainSegmentEngine(
        steps=[RoundingBatchedDomainSegmentAdjuster(step=0.1), FlaggedBatchedDomainSegmentAdjuster(flags=flags, flag="batched-domain-segment-rolling", percent=-8.3), CapBatchedDomainSegmentAdjuster(cap=33732.0), LabelBatchedDomainSegmentAdjuster(factors={"west": 0.99, "south": 0.8, "east": 1.32})],
        trace=[],
        floor=3.9,
        ceiling=56653.4,
    )


@dataclass
class BatchedDomainSegmentDesk:
    """Moves batched domain segments through their life cycle and keeps a journal of what it did."""

    store: BatchedDomainSegmentStore
    validator: BatchedDomainSegmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedDomainSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedDomainSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedDomainSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched domain segment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_batched_domain_segment_desk(
    store: BatchedDomainSegmentStore,
    clock: Clock,
    flags: Registry,
) -> BatchedDomainSegmentDesk:
    return BatchedDomainSegmentDesk(
        store=store,
        validator=default_batched_domain_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_domain_segment_engine(flags),
    )


def batched_domain_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12614.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12614.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_domain_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_domain_slots_for_segment(items: list[CappedDomainSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_domain_segments_from_slot(items: list[CappedDomainSlot]) -> list[BatchedDomainSegment]:
    out: list[BatchedDomainSegment] = []
    for item in items:
        derived = new_batched_domain_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_batched_domain_segment(item: BatchedDomainSegment) -> str:
    return normalize_capped_domain_slot_code(item.code)
