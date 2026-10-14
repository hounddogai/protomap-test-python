"""Pending partition plan segments: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PendingPartitionPlanSegmentStatus(StrEnum):
    """Where a pending partition plan segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingPartitionPlanSegment:
    """One pending partition plan segment, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    floor_value: float
    locale: str
    null_ratio: float
    job_id: str
    ends_at: int
    pinned: bool
    status: PendingPartitionPlanSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPartitionPlanSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingPartitionPlanSegmentStatus) -> bool:
        match self.status:
            case PendingPartitionPlanSegmentStatus.PLANNED:
                return next_ == PendingPartitionPlanSegmentStatus.IN_PROGRESS or next_ == PendingPartitionPlanSegmentStatus.COMPLETED
            case PendingPartitionPlanSegmentStatus.SCHEDULED:
                match next_:
                    case PendingPartitionPlanSegmentStatus.COMPLETED:
                        return True
                return False
            case PendingPartitionPlanSegmentStatus.IN_PROGRESS:
                match next_:
                    case PendingPartitionPlanSegmentStatus.COMPLETED | PendingPartitionPlanSegmentStatus.CANCELLED:
                        return True
                return False
            case PendingPartitionPlanSegmentStatus.COMPLETED:
                return next_ == PendingPartitionPlanSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: PendingPartitionPlanSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending partition plan segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(self.null_ratio + float(self.ends_at), 2)

    def copy(self) -> PendingPartitionPlanSegment:
        return PendingPartitionPlanSegment(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            locale=self.locale,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            ends_at=self.ends_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_partition_plan_segment(code: str, title: str) -> PendingPartitionPlanSegment:
    """Starts a pending partition plan segment in status planned."""
    return PendingPartitionPlanSegment(
        code=code,
        title=title,
        external_ref="",
        floor_value=0.0,
        locale="",
        null_ratio=0.0,
        job_id="",
        ends_at=0,
        pinned=False,
        status=PendingPartitionPlanSegmentStatus.PLANNED,
    )


class PendingPartitionPlanSegmentRule(Protocol):
    """A rule a pending partition plan segment must pass. Check returns its problems, or none."""

    def check(self, item: PendingPartitionPlanSegment) -> list[str]: ...


@dataclass
class PendingPartitionPlanSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PendingPartitionPlanSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class PendingPartitionPlanSegmentPinnedGuardRule:
    limit: float

    def check(self, item: PendingPartitionPlanSegment) -> list[str]:
        if item.pinned and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingPartitionPlanSegmentRequiredExternalRefRule:
    message: str

    def check(self, item: PendingPartitionPlanSegment) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingPartitionPlanSegmentValidator:
    """Runs every rule of a pending partition plan segment."""

    rules: list[PendingPartitionPlanSegmentRule]

    def validate(self, item: PendingPartitionPlanSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingPartitionPlanSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPartitionPlanSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_partition_plan_segment_validator() -> PendingPartitionPlanSegmentValidator:
    return PendingPartitionPlanSegmentValidator(
        rules=[PendingPartitionPlanSegmentAllowedTitleRule(allowed=["regional", "lenient", "tiered"]), PendingPartitionPlanSegmentPinnedGuardRule(limit=0.4), PendingPartitionPlanSegmentRequiredExternalRefRule(message="pending partition plan segment needs a value")],
    )


class PendingPartitionPlanSegmentStore(Protocol):
    """Keeps pending partition plan segments by code."""

    def find(self, code: str) -> PendingPartitionPlanSegment | None: ...

    def save(self, item: PendingPartitionPlanSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPartitionPlanSegment]: ...


@dataclass
class MemoryPendingPartitionPlanSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPartitionPlanSegment]
    order: list[str]

    def find(self, code: str) -> PendingPartitionPlanSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPartitionPlanSegment) -> None:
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

    def list(self) -> list[PendingPartitionPlanSegment]:
        out: list[PendingPartitionPlanSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_partition_plan_segment_store() -> PendingPartitionPlanSegmentStore:
    return MemoryPendingPartitionPlanSegmentStore(items={}, order=[])


@dataclass
class CachedPendingPartitionPlanSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPartitionPlanSegmentStore
    entries: dict[str, PendingPartitionPlanSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPartitionPlanSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPartitionPlanSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPartitionPlanSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPartitionPlanSegment]:
        return self.inner.list()


def new_cached_pending_partition_plan_segment_store(
    inner: MemoryPendingPartitionPlanSegmentStore,
    ttl: int,
    clock: Clock,
) -> PendingPartitionPlanSegmentStore:
    return CachedPendingPartitionPlanSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPartitionPlanSegmentQuery:
    """Selects pending partition plan segments. Empty fields match all."""

    locale: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPartitionPlanSegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPartitionPlanSegment]) -> list[PendingPartitionPlanSegment]:
        matched: list[PendingPartitionPlanSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_partition_plan_segments(
    store: PendingPartitionPlanSegmentStore,
    query: PendingPartitionPlanSegmentQuery,
) -> list[PendingPartitionPlanSegment]:
    return query.apply(store.list())


class PendingPartitionPlanSegmentStep(Protocol):
    """One step of the pending partition plan segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float: ...


@dataclass
class CapPendingPartitionPlanSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingPartitionPlanSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingPartitionPlanSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingPartitionPlanSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentPendingPartitionPlanSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocalePendingPartitionPlanSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingPartitionPlanSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingPartitionPlanSegmentEngine:
    """Runs the pending partition plan segment steps in order and keeps a trace of each."""

    steps: list[PendingPartitionPlanSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingPartitionPlanSegment) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingPartitionPlanSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_partition_plan_segment_engine(flags: Registry) -> PendingPartitionPlanSegmentEngine:
    return PendingPartitionPlanSegmentEngine(
        steps=[CapPendingPartitionPlanSegmentAdjuster(cap=6637.0), TieredPendingPartitionPlanSegmentAdjuster(bounds=[1924.0, 9846.0], rates=[0.93, 1.1]), MinimumPendingPartitionPlanSegmentAdjuster(minimum=8.7), FlaggedPendingPartitionPlanSegmentAdjuster(flags=flags, flag="pending-partition-plan-segment-manual", percent=7.9), PercentPendingPartitionPlanSegmentAdjuster(percent=9.2), LocalePendingPartitionPlanSegmentAdjuster(factors={"north": 0.92, "online": 0.81})],
        trace=[],
        floor=0.3,
        ceiling=13006.2,
    )


@dataclass
class PendingPartitionPlanSegmentDesk:
    """Moves pending partition plan segments through their life cycle and keeps a journal of what it did."""

    store: PendingPartitionPlanSegmentStore
    validator: PendingPartitionPlanSegmentValidator
    clock: Clock
    journal: list[str]
    engine: PendingPartitionPlanSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingPartitionPlanSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingPartitionPlanSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending partition plan segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_partition_plan_segment_desk(
    store: PendingPartitionPlanSegmentStore,
    clock: Clock,
    flags: Registry,
) -> PendingPartitionPlanSegmentDesk:
    return PendingPartitionPlanSegmentDesk(
        store=store,
        validator=default_pending_partition_plan_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_partition_plan_segment_engine(flags),
    )


def pending_partition_plan_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94034.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94034.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_partition_plan_segment_code(code: str) -> str:
    """Puts a pending partition plan segment code in its canonical PPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPPS-"):
        return clean
    return f"PPPS-{clean.replace(' ', '-')}"


def pending_partition_plan_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_partition_plan_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
