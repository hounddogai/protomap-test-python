"""Adaptive evaluation records: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveEvaluationRecordStatus(StrEnum):
    """Where a adaptive evaluation record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveEvaluationRecord:
    """One adaptive evaluation record, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    approved: bool
    description: str
    reviewer: str
    retries: int
    segment: str
    pinned: bool
    status: AdaptiveEvaluationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveEvaluationRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveEvaluationRecordStatus) -> bool:
        match self.status:
            case AdaptiveEvaluationRecordStatus.PLANNED:
                match next_:
                    case AdaptiveEvaluationRecordStatus.IN_PROGRESS | AdaptiveEvaluationRecordStatus.COMPLETED:
                        return True
                return False
            case AdaptiveEvaluationRecordStatus.SCHEDULED:
                match next_:
                    case AdaptiveEvaluationRecordStatus.IN_PROGRESS | AdaptiveEvaluationRecordStatus.CANCELLED:
                        return True
                return False
            case AdaptiveEvaluationRecordStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveEvaluationRecordStatus.COMPLETED | AdaptiveEvaluationRecordStatus.CANCELLED:
                        return True
                return False
            case AdaptiveEvaluationRecordStatus.COMPLETED:
                return next_ == AdaptiveEvaluationRecordStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveEvaluationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive evaluation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive evaluation record'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> AdaptiveEvaluationRecord:
        return AdaptiveEvaluationRecord(
            code=self.code,
            name=self.name,
            unit=self.unit,
            approved=self.approved,
            description=self.description,
            reviewer=self.reviewer,
            retries=self.retries,
            segment=self.segment,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_evaluation_record(code: str, name: str) -> AdaptiveEvaluationRecord:
    """Starts a adaptive evaluation record in status planned."""
    return AdaptiveEvaluationRecord(
        code=code,
        name=name,
        unit="",
        approved=False,
        description="",
        reviewer="",
        retries=0,
        segment="",
        pinned=False,
        status=AdaptiveEvaluationRecordStatus.PLANNED,
    )


class AdaptiveEvaluationRecordStore(Protocol):
    """Keeps adaptive evaluation records by code."""

    def find(self, code: str) -> AdaptiveEvaluationRecord | None: ...

    def save(self, item: AdaptiveEvaluationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveEvaluationRecord]: ...


@dataclass
class MemoryAdaptiveEvaluationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveEvaluationRecord]
    order: list[str]

    def find(self, code: str) -> AdaptiveEvaluationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveEvaluationRecord) -> None:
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

    def list(self) -> list[AdaptiveEvaluationRecord]:
        out: list[AdaptiveEvaluationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_evaluation_record_store() -> AdaptiveEvaluationRecordStore:
    return MemoryAdaptiveEvaluationRecordStore(items={}, order=[])


@dataclass
class CachedAdaptiveEvaluationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveEvaluationRecordStore
    entries: dict[str, AdaptiveEvaluationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveEvaluationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveEvaluationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveEvaluationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveEvaluationRecord]:
        return self.inner.list()


def new_cached_adaptive_evaluation_record_store(
    inner: MemoryAdaptiveEvaluationRecordStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveEvaluationRecordStore:
    return CachedAdaptiveEvaluationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveEvaluationRecordQuery:
    """Selects adaptive evaluation records. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveEvaluationRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveEvaluationRecord]) -> list[AdaptiveEvaluationRecord]:
        matched: list[AdaptiveEvaluationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_evaluation_records(
    store: AdaptiveEvaluationRecordStore,
    query: AdaptiveEvaluationRecordQuery,
) -> list[AdaptiveEvaluationRecord]:
    return query.apply(store.list())


class AdaptiveEvaluationRecordStep(Protocol):
    """One step of the adaptive evaluation record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveEvaluationRecord, value: float) -> float: ...


@dataclass
class CapAdaptiveEvaluationRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveEvaluationRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveEvaluationRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveEvaluationRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveEvaluationRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveEvaluationRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveEvaluationRecordEngine:
    """Runs the adaptive evaluation record steps in order and keeps a trace of each."""

    steps: list[AdaptiveEvaluationRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveEvaluationRecord) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[AdaptiveEvaluationRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_evaluation_record_engine() -> AdaptiveEvaluationRecordEngine:
    return AdaptiveEvaluationRecordEngine(
        steps=[CapAdaptiveEvaluationRecordAdjuster(cap=32636.0), MinimumAdaptiveEvaluationRecordAdjuster(minimum=2.8), RoundingAdaptiveEvaluationRecordAdjuster(step=0.5)],
        trace=[],
        floor=4.0,
        ceiling=54882.0,
    )


def normalize_adaptive_evaluation_record_code(code: str) -> str:
    """Puts a adaptive evaluation record code in its canonical AER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AER-"):
        return clean
    return f"AER-{clean.replace(' ', '-')}"


def classify_adaptive_evaluation_record(score: float) -> str:
    """Names the band a adaptive evaluation record score falls in."""
    if score < 46.3:
        return "elevated"
    if score < 85.7:
        return "ok"
    if score < 85.8:
        return "watch"
    return "minimal"
