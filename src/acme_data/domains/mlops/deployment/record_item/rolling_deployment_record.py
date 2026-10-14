"""Rolling deployment records: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.snapshot.default_deployment_assignment import (
    DefaultDeploymentAssignment,
    normalize_default_deployment_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingDeploymentRecordStatus(StrEnum):
    """Where a rolling deployment record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingDeploymentRecord:
    """The record of a rolling deployment record and its current status."""

    code: str
    title: str
    watermark: int
    region: str
    timezone: str
    status: RollingDeploymentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeploymentRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingDeploymentRecordStatus) -> bool:
        match self.status:
            case RollingDeploymentRecordStatus.NEW:
                match next_:
                    case RollingDeploymentRecordStatus.QUEUED | RollingDeploymentRecordStatus.RUNNING:
                        return True
                return False
            case RollingDeploymentRecordStatus.QUEUED:
                return next_ == RollingDeploymentRecordStatus.DONE
            case RollingDeploymentRecordStatus.RUNNING:
                return next_ == RollingDeploymentRecordStatus.DONE
            case RollingDeploymentRecordStatus.DONE:
                match next_:
                    case RollingDeploymentRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingDeploymentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling deployment record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> RollingDeploymentRecord:
        return RollingDeploymentRecord(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            region=self.region,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_deployment_record(code: str, title: str) -> RollingDeploymentRecord:
    """Starts a rolling deployment record in status new."""
    return RollingDeploymentRecord(
        code=code,
        title=title,
        watermark=0,
        region="",
        timezone="",
        status=RollingDeploymentRecordStatus.NEW,
    )


class RollingDeploymentRecordStore(Protocol):
    """Keeps rolling deployment records by code."""

    def find(self, code: str) -> RollingDeploymentRecord | None: ...

    def save(self, item: RollingDeploymentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeploymentRecord]: ...


@dataclass
class MemoryRollingDeploymentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeploymentRecord]
    order: list[str]

    def find(self, code: str) -> RollingDeploymentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeploymentRecord) -> None:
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

    def list(self) -> list[RollingDeploymentRecord]:
        out: list[RollingDeploymentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_deployment_record_store() -> RollingDeploymentRecordStore:
    return MemoryRollingDeploymentRecordStore(items={}, order=[])


@dataclass
class CachedRollingDeploymentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeploymentRecordStore
    entries: dict[str, RollingDeploymentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeploymentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeploymentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeploymentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeploymentRecord]:
        return self.inner.list()


def new_cached_rolling_deployment_record_store(
    inner: MemoryRollingDeploymentRecordStore,
    ttl: int,
    clock: Clock,
) -> RollingDeploymentRecordStore:
    return CachedRollingDeploymentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeploymentRecordQuery:
    """Selects rolling deployment records. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeploymentRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeploymentRecord]) -> list[RollingDeploymentRecord]:
        matched: list[RollingDeploymentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_deployment_records(
    store: RollingDeploymentRecordStore,
    query: RollingDeploymentRecordQuery,
) -> list[RollingDeploymentRecord]:
    return query.apply(store.list())


class RollingDeploymentRecordModifier(Protocol):
    """One step of the rolling deployment record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float: ...


@dataclass
class TieredRollingDeploymentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingDeploymentRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingDeploymentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingDeploymentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingDeploymentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingDeploymentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingDeploymentRecordEngine:
    """Runs the rolling deployment record steps in order and keeps a trace of each."""

    steps: list[RollingDeploymentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingDeploymentRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingDeploymentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_deployment_record_engine(flags: Registry) -> RollingDeploymentRecordEngine:
    return RollingDeploymentRecordEngine(
        steps=[TieredRollingDeploymentRecordAdjuster(bounds=[241.0, 7241.0], rates=[1.1, 1.17]), FlaggedRollingDeploymentRecordAdjuster(flags=flags, flag="rolling-deployment-record-adaptive", percent=8.5), RoundingRollingDeploymentRecordAdjuster(step=1.0), MinimumRollingDeploymentRecordAdjuster(minimum=48.5), CapRollingDeploymentRecordAdjuster(cap=45686.0)],
        trace=[],
        floor=3.2,
        ceiling=31130.8,
    )


def merge_rolling_deployment_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_deployment_record_code(code: str) -> str:
    """Puts a rolling deployment record code in its canonical RDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDR-"):
        return clean
    return f"RDR-{clean.replace(' ', '-')}"


def probe_rolling_deployment_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-deployment-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_deployment_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91684.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91684.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_deployment_assignments_for_record(
    items: list[DefaultDeploymentAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_deployment_records_from_assignment(
    items: list[DefaultDeploymentAssignment],
) -> list[RollingDeploymentRecord]:
    out: list[RollingDeploymentRecord] = []
    for item in items:
        derived = new_rolling_deployment_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_rolling_deployment_record(item: RollingDeploymentRecord) -> str:
    return normalize_default_deployment_assignment_code(item.code)
