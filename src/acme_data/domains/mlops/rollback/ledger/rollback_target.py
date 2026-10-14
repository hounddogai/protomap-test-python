"""Rollback targets: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RollbackTargetStatus(StrEnum):
    """Where a rollback target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollbackTarget:
    """A rollback target. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    created_at: int
    currency: str
    expires_at: int
    status: RollbackTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackTargetStatus) -> bool:
        match self.status:
            case RollbackTargetStatus.CREATED:
                match next_:
                    case RollbackTargetStatus.RETIRED:
                        return True
                return False
            case RollbackTargetStatus.VALIDATED:
                return next_ == RollbackTargetStatus.PUBLISHED or next_ == RollbackTargetStatus.RETIRED
            case RollbackTargetStatus.PUBLISHED:
                match next_:
                    case RollbackTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) * float(self.created_at), 2)

    def copy(self) -> RollbackTarget:
        return RollbackTarget(
            code=self.code,
            label=self.label,
            segment=self.segment,
            created_at=self.created_at,
            currency=self.currency,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rollback_target(code: str, label: str) -> RollbackTarget:
    """Starts a rollback target in status created."""
    return RollbackTarget(
        code=code,
        label=label,
        segment="",
        created_at=0,
        currency="",
        expires_at=0,
        status=RollbackTargetStatus.CREATED,
    )


class RollbackTargetStore(Protocol):
    """Keeps rollback targets by code."""

    def find(self, code: str) -> RollbackTarget | None: ...

    def save(self, item: RollbackTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackTarget]: ...


@dataclass
class MemoryRollbackTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackTarget]
    order: list[str]

    def find(self, code: str) -> RollbackTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackTarget) -> None:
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

    def list(self) -> list[RollbackTarget]:
        out: list[RollbackTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_target_store() -> RollbackTargetStore:
    return MemoryRollbackTargetStore(items={}, order=[])


@dataclass
class CachedRollbackTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackTargetStore
    entries: dict[str, RollbackTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackTarget]:
        return self.inner.list()


def new_cached_rollback_target_store(
    inner: MemoryRollbackTargetStore,
    ttl: int,
    clock: Clock,
) -> RollbackTargetStore:
    return CachedRollbackTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackTargetQuery:
    """Selects rollback targets. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackTarget]) -> list[RollbackTarget]:
        matched: list[RollbackTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_targets(store: RollbackTargetStore, query: RollbackTargetQuery) -> list[RollbackTarget]:
    return query.apply(store.list())


class RollbackTargetModifier(Protocol):
    """One step of the rollback target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackTarget, value: float) -> float: ...


@dataclass
class RoundingRollbackTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollbackTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRollbackTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollbackTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentRollbackTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollbackTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollbackTargetEngine:
    """Runs the rollback target steps in order and keeps a trace of each."""

    steps: list[RollbackTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackTarget) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RollbackTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_target_engine(flags: Registry) -> RollbackTargetEngine:
    return RollbackTargetEngine(
        steps=[RoundingRollbackTargetAdjuster(step=0.25), FlaggedRollbackTargetAdjuster(flags=flags, flag="rollback-target-strict", percent=-6.0), TieredRollbackTargetAdjuster(bounds=[195.0, 2205.0, 6788.0], rates=[1.01, 1.02, 1.13]), SegmentRollbackTargetAdjuster(factors={"south": 1.31, "central": 0.93, "east": 1.25})],
        trace=[],
        floor=2.9,
        ceiling=54833.8,
    )


def rollback_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rollback_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
