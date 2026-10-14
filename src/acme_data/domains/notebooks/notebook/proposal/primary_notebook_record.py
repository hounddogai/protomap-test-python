"""Primary notebook records: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryNotebookRecordStatus(StrEnum):
    """Where a primary notebook record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryNotebookRecord:
    """The record of a primary notebook record and its current status."""

    code: str
    name: str
    schema_version: int
    ratio: float
    sample_rate: float
    approved: bool
    dataset_id: str
    watermark: int
    status: PrimaryNotebookRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryNotebookRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryNotebookRecordStatus) -> bool:
        match self.status:
            case PrimaryNotebookRecordStatus.IDLE:
                match next_:
                    case PrimaryNotebookRecordStatus.WARMING | PrimaryNotebookRecordStatus.DRAINING:
                        return True
                return False
            case PrimaryNotebookRecordStatus.WARMING:
                match next_:
                    case PrimaryNotebookRecordStatus.DRAINING:
                        return True
                return False
            case PrimaryNotebookRecordStatus.READY:
                return next_ == PrimaryNotebookRecordStatus.DRAINING
            case PrimaryNotebookRecordStatus.DRAINING:
                match next_:
                    case PrimaryNotebookRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryNotebookRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary notebook record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.schema_version) - float(self.watermark), 2)

    def copy(self) -> PrimaryNotebookRecord:
        return PrimaryNotebookRecord(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            approved=self.approved,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_notebook_record(code: str, name: str) -> PrimaryNotebookRecord:
    """Starts a primary notebook record in status idle."""
    return PrimaryNotebookRecord(
        code=code,
        name=name,
        schema_version=0,
        ratio=0.0,
        sample_rate=0.0,
        approved=False,
        dataset_id="",
        watermark=0,
        status=PrimaryNotebookRecordStatus.IDLE,
    )


class PrimaryNotebookRecordStore(Protocol):
    """Keeps primary notebook records by code."""

    def find(self, code: str) -> PrimaryNotebookRecord | None: ...

    def save(self, item: PrimaryNotebookRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryNotebookRecord]: ...


@dataclass
class MemoryPrimaryNotebookRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryNotebookRecord]
    order: list[str]

    def find(self, code: str) -> PrimaryNotebookRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryNotebookRecord) -> None:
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

    def list(self) -> list[PrimaryNotebookRecord]:
        out: list[PrimaryNotebookRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_notebook_record_store() -> PrimaryNotebookRecordStore:
    return MemoryPrimaryNotebookRecordStore(items={}, order=[])


@dataclass
class CachedPrimaryNotebookRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryNotebookRecordStore
    entries: dict[str, PrimaryNotebookRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryNotebookRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryNotebookRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryNotebookRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryNotebookRecord]:
        return self.inner.list()


def new_cached_primary_notebook_record_store(
    inner: MemoryPrimaryNotebookRecordStore,
    ttl: int,
    clock: Clock,
) -> PrimaryNotebookRecordStore:
    return CachedPrimaryNotebookRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryNotebookRecordQuery:
    """Selects primary notebook records. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryNotebookRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryNotebookRecord]) -> list[PrimaryNotebookRecord]:
        matched: list[PrimaryNotebookRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_notebook_records(
    store: PrimaryNotebookRecordStore,
    query: PrimaryNotebookRecordQuery,
) -> list[PrimaryNotebookRecord]:
    return query.apply(store.list())


class PrimaryNotebookRecordAdjuster(Protocol):
    """One step of the primary notebook record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryNotebookRecord, value: float) -> float: ...


@dataclass
class TieredPrimaryNotebookRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryNotebookRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryNotebookRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryNotebookRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryNotebookRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryNotebookRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryNotebookRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryNotebookRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryNotebookRecordEngine:
    """Runs the primary notebook record steps in order and keeps a trace of each."""

    steps: list[PrimaryNotebookRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryNotebookRecord) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PrimaryNotebookRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_notebook_record_engine(flags: Registry) -> PrimaryNotebookRecordEngine:
    return PrimaryNotebookRecordEngine(
        steps=[TieredPrimaryNotebookRecordAdjuster(bounds=[2074.0, 3223.0, 9236.0], rates=[1.17, 1.0, 1.11]), CapPrimaryNotebookRecordAdjuster(cap=36976.0), RoundingPrimaryNotebookRecordAdjuster(step=0.1), FlaggedPrimaryNotebookRecordAdjuster(flags=flags, flag="primary-notebook-record-capped", percent=3.5)],
        trace=[],
        floor=1.4,
        ceiling=69812.6,
    )


def probe_primary_notebook_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-notebook-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_notebook_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_primary_notebook_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
