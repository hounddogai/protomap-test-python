"""Regional export targets: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class RegionalExportTargetStatus(StrEnum):
    """Where a regional export target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalExportTarget:
    """The record of a regional export target and its current status."""

    code: str
    label: str
    reviewer: str
    maximum: float
    checksum: str
    model_id: str
    approved: bool
    status: RegionalExportTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExportTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalExportTargetStatus) -> bool:
        match self.status:
            case RegionalExportTargetStatus.REQUESTED:
                match next_:
                    case RegionalExportTargetStatus.REVOKED | RegionalExportTargetStatus.EXPIRED:
                        return True
                return False
            case RegionalExportTargetStatus.GRANTED:
                return next_ == RegionalExportTargetStatus.REVOKED or next_ == RegionalExportTargetStatus.EXPIRED
            case RegionalExportTargetStatus.REVOKED:
                return next_ == RegionalExportTargetStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalExportTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional export target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> RegionalExportTarget:
        return RegionalExportTarget(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            maximum=self.maximum,
            checksum=self.checksum,
            model_id=self.model_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_export_target(code: str, label: str) -> RegionalExportTarget:
    """Starts a regional export target in status requested."""
    return RegionalExportTarget(
        code=code,
        label=label,
        reviewer="",
        maximum=0.0,
        checksum="",
        model_id="",
        approved=False,
        status=RegionalExportTargetStatus.REQUESTED,
    )


class RegionalExportTargetStore(Protocol):
    """Keeps regional export targets by code."""

    def find(self, code: str) -> RegionalExportTarget | None: ...

    def save(self, item: RegionalExportTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExportTarget]: ...


@dataclass
class MemoryRegionalExportTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExportTarget]
    order: list[str]

    def find(self, code: str) -> RegionalExportTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExportTarget) -> None:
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

    def list(self) -> list[RegionalExportTarget]:
        out: list[RegionalExportTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_export_target_store() -> RegionalExportTargetStore:
    return MemoryRegionalExportTargetStore(items={}, order=[])


@dataclass
class CachedRegionalExportTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExportTargetStore
    entries: dict[str, RegionalExportTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExportTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExportTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExportTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExportTarget]:
        return self.inner.list()


def new_cached_regional_export_target_store(
    inner: MemoryRegionalExportTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalExportTargetStore:
    return CachedRegionalExportTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExportTargetQuery:
    """Selects regional export targets. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExportTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExportTarget]) -> list[RegionalExportTarget]:
        matched: list[RegionalExportTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_export_targets(
    store: RegionalExportTargetStore,
    query: RegionalExportTargetQuery,
) -> list[RegionalExportTarget]:
    return query.apply(store.list())


class RegionalExportTargetAdjuster(Protocol):
    """One step of the regional export target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExportTarget, value: float) -> float: ...


@dataclass
class FlaggedRegionalExportTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExportTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalExportTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExportTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalExportTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalExportTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalExportTargetEngine:
    """Runs the regional export target steps in order and keeps a trace of each."""

    steps: list[RegionalExportTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalExportTarget) -> float:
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

    def evaluate_all(self, items: list[RegionalExportTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_export_target_engine(flags: Registry) -> RegionalExportTargetEngine:
    return RegionalExportTargetEngine(
        steps=[FlaggedRegionalExportTargetAdjuster(flags=flags, flag="regional-export-target-batched", percent=1.2), CapRegionalExportTargetAdjuster(cap=48880.0), MinimumRegionalExportTargetAdjuster(minimum=43.0)],
        trace=[],
        floor=0.2,
        ceiling=72767.7,
    )


def regional_export_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_export_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
