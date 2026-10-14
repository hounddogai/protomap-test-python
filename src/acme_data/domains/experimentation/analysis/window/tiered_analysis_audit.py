"""Tiered analysis audits: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredAnalysisAuditStatus(StrEnum):
    """Where a tiered analysis audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredAnalysisAudit:
    """The record of a tiered analysis audit and its current status."""

    code: str
    label: str
    unit: str
    maximum: float
    region: str
    budget: float
    attempts: int
    batch_size: int
    rate: float
    model_id: str
    schema_version: int
    status: TieredAnalysisAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisAuditStatus) -> bool:
        match self.status:
            case TieredAnalysisAuditStatus.PLANNED:
                match next_:
                    case TieredAnalysisAuditStatus.IN_PROGRESS | TieredAnalysisAuditStatus.CANCELLED:
                        return True
                return False
            case TieredAnalysisAuditStatus.SCHEDULED:
                return next_ == TieredAnalysisAuditStatus.COMPLETED or next_ == TieredAnalysisAuditStatus.CANCELLED
            case TieredAnalysisAuditStatus.IN_PROGRESS:
                match next_:
                    case TieredAnalysisAuditStatus.COMPLETED | TieredAnalysisAuditStatus.CANCELLED:
                        return True
                return False
            case TieredAnalysisAuditStatus.COMPLETED:
                return next_ == TieredAnalysisAuditStatus.CANCELLED
        return False

    def move_to(self, next_: TieredAnalysisAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'tiered analysis audit'} {self.code}"

    def net_volume(self) -> float:
        return round(self.budget * self.maximum, 2)

    def copy(self) -> TieredAnalysisAudit:
        return TieredAnalysisAudit(
            code=self.code,
            label=self.label,
            unit=self.unit,
            maximum=self.maximum,
            region=self.region,
            budget=self.budget,
            attempts=self.attempts,
            batch_size=self.batch_size,
            rate=self.rate,
            model_id=self.model_id,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_analysis_audit(code: str, label: str) -> TieredAnalysisAudit:
    """Starts a tiered analysis audit in status planned."""
    return TieredAnalysisAudit(
        code=code,
        label=label,
        unit="",
        maximum=0.0,
        region="",
        budget=0.0,
        attempts=0,
        batch_size=0,
        rate=0.0,
        model_id="",
        schema_version=0,
        status=TieredAnalysisAuditStatus.PLANNED,
    )


class TieredAnalysisAuditStore(Protocol):
    """Keeps tiered analysis audits by code."""

    def find(self, code: str) -> TieredAnalysisAudit | None: ...

    def save(self, item: TieredAnalysisAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredAnalysisAudit]: ...


@dataclass
class MemoryTieredAnalysisAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredAnalysisAudit]
    order: list[str]

    def find(self, code: str) -> TieredAnalysisAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredAnalysisAudit) -> None:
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

    def list(self) -> list[TieredAnalysisAudit]:
        out: list[TieredAnalysisAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_analysis_audit_store() -> TieredAnalysisAuditStore:
    return MemoryTieredAnalysisAuditStore(items={}, order=[])


@dataclass
class CachedTieredAnalysisAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredAnalysisAuditStore
    entries: dict[str, TieredAnalysisAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredAnalysisAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredAnalysisAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredAnalysisAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredAnalysisAudit]:
        return self.inner.list()


def new_cached_tiered_analysis_audit_store(
    inner: MemoryTieredAnalysisAuditStore,
    ttl: int,
    clock: Clock,
) -> TieredAnalysisAuditStore:
    return CachedTieredAnalysisAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredAnalysisAuditQuery:
    """Selects tiered analysis audits. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredAnalysisAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredAnalysisAudit]) -> list[TieredAnalysisAudit]:
        matched: list[TieredAnalysisAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_analysis_audits(
    store: TieredAnalysisAuditStore,
    query: TieredAnalysisAuditQuery,
) -> list[TieredAnalysisAudit]:
    return query.apply(store.list())


class TieredAnalysisAuditStep(Protocol):
    """One step of the tiered analysis audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAnalysisAudit, value: float) -> float: ...


@dataclass
class PercentTieredAnalysisAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredAnalysisAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitTieredAnalysisAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredAnalysisAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredAnalysisAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredAnalysisAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredAnalysisAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredAnalysisAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAnalysisAuditEngine:
    """Runs the tiered analysis audit steps in order and keeps a trace of each."""

    steps: list[TieredAnalysisAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredAnalysisAudit) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[TieredAnalysisAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_analysis_audit_engine() -> TieredAnalysisAuditEngine:
    return TieredAnalysisAuditEngine(
        steps=[PercentTieredAnalysisAuditAdjuster(percent=-20.2), UnitTieredAnalysisAuditAdjuster(factors={"east": 1.17, "central": 1.0, "north": 1.39}), RoundingTieredAnalysisAuditAdjuster(step=0.5), MinimumTieredAnalysisAuditAdjuster(minimum=2.5)],
        trace=[],
        floor=3.6,
        ceiling=10341.9,
    )


def tiered_analysis_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_tiered_analysis_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
