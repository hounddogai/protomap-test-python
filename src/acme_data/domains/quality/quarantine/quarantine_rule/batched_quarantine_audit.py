"""Batched quarantine audits: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedQuarantineAuditStatus(StrEnum):
    """Where a batched quarantine audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedQuarantineAudit:
    """The record of a batched quarantine audit and its current status."""

    code: str
    name: str
    label: str
    checksum: str
    drift: float
    created_at: int
    column: str
    null_ratio: float
    status: BatchedQuarantineAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQuarantineAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedQuarantineAuditStatus) -> bool:
        match self.status:
            case BatchedQuarantineAuditStatus.IDLE:
                return next_ == BatchedQuarantineAuditStatus.STOPPED
            case BatchedQuarantineAuditStatus.WARMING:
                match next_:
                    case BatchedQuarantineAuditStatus.STOPPED:
                        return True
                return False
            case BatchedQuarantineAuditStatus.READY:
                return next_ == BatchedQuarantineAuditStatus.DRAINING or next_ == BatchedQuarantineAuditStatus.STOPPED
            case BatchedQuarantineAuditStatus.DRAINING:
                return next_ == BatchedQuarantineAuditStatus.STOPPED
        return False

    def move_to(self, next_: BatchedQuarantineAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched quarantine audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched quarantine audit'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift + float(self.created_at), 2)

    def copy(self) -> BatchedQuarantineAudit:
        return BatchedQuarantineAudit(
            code=self.code,
            name=self.name,
            label=self.label,
            checksum=self.checksum,
            drift=self.drift,
            created_at=self.created_at,
            column=self.column,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_quarantine_audit(code: str, name: str) -> BatchedQuarantineAudit:
    """Starts a batched quarantine audit in status idle."""
    return BatchedQuarantineAudit(
        code=code,
        name=name,
        label="",
        checksum="",
        drift=0.0,
        created_at=0,
        column="",
        null_ratio=0.0,
        status=BatchedQuarantineAuditStatus.IDLE,
    )


class BatchedQuarantineAuditRule(Protocol):
    """A rule a batched quarantine audit must pass. Check returns its problems, or none."""

    def check(self, item: BatchedQuarantineAudit) -> list[str]: ...


@dataclass
class BatchedQuarantineAuditCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedQuarantineAuditCodeLengthRule:
    max_length: int

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQuarantineAuditRequiredNameRule:
    message: str

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedQuarantineAuditCodePrefixRule:
    prefix: str

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedQuarantineAuditNameLengthRule:
    max_length: int

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQuarantineAuditLabelLengthRule:
    max_length: int

    def check(self, item: BatchedQuarantineAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedQuarantineAuditValidator:
    """Runs every rule of a batched quarantine audit."""

    rules: list[BatchedQuarantineAuditRule]

    def validate(self, item: BatchedQuarantineAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedQuarantineAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedQuarantineAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_quarantine_audit_validator() -> BatchedQuarantineAuditValidator:
    return BatchedQuarantineAuditValidator(
        rules=[BatchedQuarantineAuditCreatedAtRangeRule(min=64, max=255), BatchedQuarantineAuditCodeLengthRule(max_length=16), BatchedQuarantineAuditRequiredNameRule(message="batched quarantine audit needs a value"), BatchedQuarantineAuditCodePrefixRule(prefix="X"), BatchedQuarantineAuditNameLengthRule(max_length=80), BatchedQuarantineAuditLabelLengthRule(max_length=255)],
    )


class BatchedQuarantineAuditStore(Protocol):
    """Keeps batched quarantine audits by code."""

    def find(self, code: str) -> BatchedQuarantineAudit | None: ...

    def save(self, item: BatchedQuarantineAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQuarantineAudit]: ...


@dataclass
class MemoryBatchedQuarantineAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQuarantineAudit]
    order: list[str]

    def find(self, code: str) -> BatchedQuarantineAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQuarantineAudit) -> None:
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

    def list(self) -> list[BatchedQuarantineAudit]:
        out: list[BatchedQuarantineAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_quarantine_audit_store() -> BatchedQuarantineAuditStore:
    return MemoryBatchedQuarantineAuditStore(items={}, order=[])


@dataclass
class CachedBatchedQuarantineAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQuarantineAuditStore
    entries: dict[str, BatchedQuarantineAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQuarantineAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQuarantineAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQuarantineAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQuarantineAudit]:
        return self.inner.list()


def new_cached_batched_quarantine_audit_store(
    inner: MemoryBatchedQuarantineAuditStore,
    ttl: int,
    clock: Clock,
) -> BatchedQuarantineAuditStore:
    return CachedBatchedQuarantineAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQuarantineAuditQuery:
    """Selects batched quarantine audits. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQuarantineAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQuarantineAudit]) -> list[BatchedQuarantineAudit]:
        matched: list[BatchedQuarantineAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_quarantine_audits(
    store: BatchedQuarantineAuditStore,
    query: BatchedQuarantineAuditQuery,
) -> list[BatchedQuarantineAudit]:
    return query.apply(store.list())


class BatchedQuarantineAuditFactor(Protocol):
    """One step of the batched quarantine audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQuarantineAudit, value: float) -> float: ...


@dataclass
class FlaggedBatchedQuarantineAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQuarantineAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedQuarantineAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedQuarantineAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedQuarantineAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedQuarantineAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedQuarantineAuditEngine:
    """Runs the batched quarantine audit steps in order and keeps a trace of each."""

    steps: list[BatchedQuarantineAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedQuarantineAudit) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedQuarantineAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_quarantine_audit_engine(flags: Registry) -> BatchedQuarantineAuditEngine:
    return BatchedQuarantineAuditEngine(
        steps=[FlaggedBatchedQuarantineAuditAdjuster(flags=flags, flag="batched-quarantine-audit-strict", percent=4.8), MinimumBatchedQuarantineAuditAdjuster(minimum=3.9), TieredBatchedQuarantineAuditAdjuster(bounds=[2393.0, 2971.0], rates=[0.96, 1.04])],
        trace=[],
        floor=1.6,
        ceiling=70051.7,
    )


def classify_batched_quarantine_audit(score: float) -> str:
    """Names the band a batched quarantine audit score falls in."""
    if score < 46.4:
        return "watch"
    if score < 51.4:
        return "elevated"
    if score < 60.1:
        return "critical"
    if score < 88.2:
        return "low"
    return "high"


def batched_quarantine_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_quarantine_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
