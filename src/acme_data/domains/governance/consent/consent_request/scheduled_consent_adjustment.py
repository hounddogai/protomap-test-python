"""Scheduled consent adjustments: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ScheduledConsentAdjustmentStatus(StrEnum):
    """Where a scheduled consent adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledConsentAdjustment:
    """A scheduled consent adjustment. Its code is unique within a tenant."""

    code: str
    title: str
    grace_days: int
    ends_at: int
    schema_version: int
    channel: str
    status: ScheduledConsentAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsentAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsentAdjustmentStatus) -> bool:
        match self.status:
            case ScheduledConsentAdjustmentStatus.NEW:
                match next_:
                    case ScheduledConsentAdjustmentStatus.QUEUED | ScheduledConsentAdjustmentStatus.DONE:
                        return True
                return False
            case ScheduledConsentAdjustmentStatus.QUEUED:
                return next_ == ScheduledConsentAdjustmentStatus.DONE
            case ScheduledConsentAdjustmentStatus.RUNNING:
                match next_:
                    case ScheduledConsentAdjustmentStatus.DONE | ScheduledConsentAdjustmentStatus.FAILED:
                        return True
                return False
            case ScheduledConsentAdjustmentStatus.DONE:
                return next_ == ScheduledConsentAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: ScheduledConsentAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consent adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'scheduled consent adjustment'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) + float(self.grace_days), 2)

    def copy(self) -> ScheduledConsentAdjustment:
        return ScheduledConsentAdjustment(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            ends_at=self.ends_at,
            schema_version=self.schema_version,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_consent_adjustment(code: str, title: str) -> ScheduledConsentAdjustment:
    """Starts a scheduled consent adjustment in status new."""
    return ScheduledConsentAdjustment(
        code=code,
        title=title,
        grace_days=0,
        ends_at=0,
        schema_version=0,
        channel="",
        status=ScheduledConsentAdjustmentStatus.NEW,
    )


class ScheduledConsentAdjustmentStore(Protocol):
    """Keeps scheduled consent adjustments by code."""

    def find(self, code: str) -> ScheduledConsentAdjustment | None: ...

    def save(self, item: ScheduledConsentAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsentAdjustment]: ...


@dataclass
class MemoryScheduledConsentAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsentAdjustment]
    order: list[str]

    def find(self, code: str) -> ScheduledConsentAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsentAdjustment) -> None:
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

    def list(self) -> list[ScheduledConsentAdjustment]:
        out: list[ScheduledConsentAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consent_adjustment_store() -> ScheduledConsentAdjustmentStore:
    return MemoryScheduledConsentAdjustmentStore(items={}, order=[])


@dataclass
class CachedScheduledConsentAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsentAdjustmentStore
    entries: dict[str, ScheduledConsentAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsentAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsentAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsentAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsentAdjustment]:
        return self.inner.list()


def new_cached_scheduled_consent_adjustment_store(
    inner: MemoryScheduledConsentAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsentAdjustmentStore:
    return CachedScheduledConsentAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsentAdjustmentQuery:
    """Selects scheduled consent adjustments. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsentAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsentAdjustment]) -> list[ScheduledConsentAdjustment]:
        matched: list[ScheduledConsentAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consent_adjustments(
    store: ScheduledConsentAdjustmentStore,
    query: ScheduledConsentAdjustmentQuery,
) -> list[ScheduledConsentAdjustment]:
    return query.apply(store.list())


class ScheduledConsentAdjustmentAdjuster(Protocol):
    """One step of the scheduled consent adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float: ...


@dataclass
class ChannelScheduledConsentAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledConsentAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledConsentAdjustmentSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class FlaggedScheduledConsentAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledConsentAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledConsentAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledConsentAdjustmentEngine:
    """Runs the scheduled consent adjustment steps in order and keeps a trace of each."""

    steps: list[ScheduledConsentAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledConsentAdjustment) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ScheduledConsentAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_consent_adjustment_engine(flags: Registry) -> ScheduledConsentAdjustmentEngine:
    return ScheduledConsentAdjustmentEngine(
        steps=[ChannelScheduledConsentAdjustmentAdjuster(factors={"north": 0.79}), CapScheduledConsentAdjustmentAdjuster(cap=38791.0), ScheduledConsentAdjustmentSchemaVersionOffsetAdjuster(weight=1.9), FlaggedScheduledConsentAdjustmentAdjuster(flags=flags, flag="scheduled-consent-adjustment-default", percent=6.8), MinimumScheduledConsentAdjustmentAdjuster(minimum=47.5)],
        trace=[],
        floor=3.9,
        ceiling=30889.9,
    )


def normalize_scheduled_consent_adjustment_code(code: str) -> str:
    """Puts a scheduled consent adjustment code in its canonical SCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCA-"):
        return clean
    return f"SCA-{clean.replace(' ', '-')}"


def merge_scheduled_consent_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
