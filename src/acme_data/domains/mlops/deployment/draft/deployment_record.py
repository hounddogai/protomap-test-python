"""Deployment records: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DeploymentRecordStatus(StrEnum):
    """Where a deployment record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentRecord:
    """One deployment record, with what the planners need to act on it."""

    code: str
    name: str
    timezone: str
    reviewer: str
    external_ref: str
    maximum: float
    status: DeploymentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentRecordStatus) -> bool:
        match self.status:
            case DeploymentRecordStatus.NEW:
                return next_ == DeploymentRecordStatus.RUNNING
            case DeploymentRecordStatus.QUEUED:
                match next_:
                    case DeploymentRecordStatus.RUNNING | DeploymentRecordStatus.FAILED:
                        return True
                return False
            case DeploymentRecordStatus.RUNNING:
                match next_:
                    case DeploymentRecordStatus.FAILED:
                        return True
                return False
            case DeploymentRecordStatus.DONE:
                return next_ == DeploymentRecordStatus.FAILED
        return False

    def move_to(self, next_: DeploymentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> DeploymentRecord:
        return DeploymentRecord(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_record(code: str, name: str) -> DeploymentRecord:
    """Starts a deployment record in status new."""
    return DeploymentRecord(
        code=code,
        name=name,
        timezone="",
        reviewer="",
        external_ref="",
        maximum=0.0,
        status=DeploymentRecordStatus.NEW,
    )


class DeploymentRecordStore(Protocol):
    """Keeps deployment records by code."""

    def find(self, code: str) -> DeploymentRecord | None: ...

    def save(self, item: DeploymentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentRecord]: ...


@dataclass
class MemoryDeploymentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentRecord]
    order: list[str]

    def find(self, code: str) -> DeploymentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentRecord) -> None:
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

    def list(self) -> list[DeploymentRecord]:
        out: list[DeploymentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_record_store() -> DeploymentRecordStore:
    return MemoryDeploymentRecordStore(items={}, order=[])


@dataclass
class CachedDeploymentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentRecordStore
    entries: dict[str, DeploymentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentRecord]:
        return self.inner.list()


def new_cached_deployment_record_store(
    inner: MemoryDeploymentRecordStore,
    ttl: int,
    clock: Clock,
) -> DeploymentRecordStore:
    return CachedDeploymentRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentRecordQuery:
    """Selects deployment records. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentRecord]) -> list[DeploymentRecord]:
        matched: list[DeploymentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_records(store: DeploymentRecordStore, query: DeploymentRecordQuery) -> list[DeploymentRecord]:
    return query.apply(store.list())


class DeploymentRecordAdjuster(Protocol):
    """One step of the deployment record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentRecord, value: float) -> float: ...


@dataclass
class PercentDeploymentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDeploymentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentRecordEngine:
    """Runs the deployment record steps in order and keeps a trace of each."""

    steps: list[DeploymentRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentRecord) -> float:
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

    def evaluate_all(self, items: list[DeploymentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_record_engine() -> DeploymentRecordEngine:
    return DeploymentRecordEngine(
        steps=[PercentDeploymentRecordAdjuster(percent=22.8), RoundingDeploymentRecordAdjuster(step=0.05), TieredDeploymentRecordAdjuster(bounds=[229.0, 2318.0], rates=[0.91, 0.82]), CapDeploymentRecordAdjuster(cap=36566.0)],
        trace=[],
        floor=1.8,
        ceiling=30025.4,
    )


def deployment_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_deployment_record_code(code: str) -> str:
    """Puts a deployment record code in its canonical DR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DR-"):
        return clean
    return f"DR-{clean.replace(' ', '-')}"
