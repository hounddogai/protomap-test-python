"""Fallback purpose schedules: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.rule.batched_audit_bundle import BatchedAuditBundle
from acme_data.domains.governance.audit.rule.capped_audit_digest import capped_audit_digest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class FallbackPurposeScheduleStatus(StrEnum):
    """Where a fallback purpose schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackPurposeSchedule:
    """A fallback purpose schedule. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    summary: str
    feature_name: str
    ends_at: int
    duration_minutes: int
    name: str
    status: FallbackPurposeScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackPurposeScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackPurposeScheduleStatus) -> bool:
        match self.status:
            case FallbackPurposeScheduleStatus.OPEN:
                match next_:
                    case FallbackPurposeScheduleStatus.RESOLVED | FallbackPurposeScheduleStatus.ARCHIVED:
                        return True
                return False
            case FallbackPurposeScheduleStatus.IN_REVIEW:
                match next_:
                    case FallbackPurposeScheduleStatus.RESOLVED:
                        return True
                return False
            case FallbackPurposeScheduleStatus.RESOLVED:
                return next_ == FallbackPurposeScheduleStatus.REOPENED or next_ == FallbackPurposeScheduleStatus.ARCHIVED
            case FallbackPurposeScheduleStatus.REOPENED:
                match next_:
                    case FallbackPurposeScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackPurposeScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback purpose schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) + float(self.ends_at), 2)

    def copy(self) -> FallbackPurposeSchedule:
        return FallbackPurposeSchedule(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            summary=self.summary,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_purpose_schedule(code: str, title: str) -> FallbackPurposeSchedule:
    """Starts a fallback purpose schedule in status open."""
    return FallbackPurposeSchedule(
        code=code,
        title=title,
        checksum="",
        summary="",
        feature_name="",
        ends_at=0,
        duration_minutes=0,
        name="",
        status=FallbackPurposeScheduleStatus.OPEN,
    )


class FallbackPurposeScheduleStore(Protocol):
    """Keeps fallback purpose schedules by code."""

    def find(self, code: str) -> FallbackPurposeSchedule | None: ...

    def save(self, item: FallbackPurposeSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackPurposeSchedule]: ...


@dataclass
class MemoryFallbackPurposeScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackPurposeSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackPurposeSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackPurposeSchedule) -> None:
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

    def list(self) -> list[FallbackPurposeSchedule]:
        out: list[FallbackPurposeSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_purpose_schedule_store() -> FallbackPurposeScheduleStore:
    return MemoryFallbackPurposeScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackPurposeScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackPurposeScheduleStore
    entries: dict[str, FallbackPurposeSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackPurposeSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackPurposeSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackPurposeSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackPurposeSchedule]:
        return self.inner.list()


def new_cached_fallback_purpose_schedule_store(
    inner: MemoryFallbackPurposeScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackPurposeScheduleStore:
    return CachedFallbackPurposeScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackPurposeScheduleQuery:
    """Selects fallback purpose schedules. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackPurposeSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackPurposeSchedule]) -> list[FallbackPurposeSchedule]:
        matched: list[FallbackPurposeSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_purpose_schedules(
    store: FallbackPurposeScheduleStore,
    query: FallbackPurposeScheduleQuery,
) -> list[FallbackPurposeSchedule]:
    return query.apply(store.list())


class FallbackPurposeScheduleFactor(Protocol):
    """One step of the fallback purpose schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float: ...


@dataclass
class FallbackPurposeScheduleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TitleFallbackPurposeScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackPurposeScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackPurposeScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackPurposeScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackPurposeScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackPurposeSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackPurposeScheduleEngine:
    """Runs the fallback purpose schedule steps in order and keeps a trace of each."""

    steps: list[FallbackPurposeScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackPurposeSchedule) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackPurposeSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_purpose_schedule_engine(flags: Registry) -> FallbackPurposeScheduleEngine:
    return FallbackPurposeScheduleEngine(
        steps=[FallbackPurposeScheduleEndsAtOffsetAdjuster(weight=1.86), TitleFallbackPurposeScheduleAdjuster(factors={"retail": 1.07, "central": 1.25, "west": 1.08}), PercentFallbackPurposeScheduleAdjuster(percent=10.8), FlaggedFallbackPurposeScheduleAdjuster(flags=flags, flag="fallback-purpose-schedule-legacy", percent=-8.7), CapFallbackPurposeScheduleAdjuster(cap=34518.0), MinimumFallbackPurposeScheduleAdjuster(minimum=27.4)],
        trace=[],
        floor=4.6,
        ceiling=17080.6,
    )


@dataclass
class FallbackPurposeScheduleView:
    """How screens and exports show a fallback purpose schedule."""

    code: str
    title: str
    checksum: str
    summary: str
    feature_name: str
    ends_at: str
    duration_minutes: str
    name: str
    status_label: str


def to_fallback_purpose_schedule_view(item: FallbackPurposeSchedule) -> FallbackPurposeScheduleView:
    return FallbackPurposeScheduleView(
        code=truncate(item.code, 40),
        title=item.title,
        checksum=truncate(item.checksum, 40),
        summary=item.summary,
        feature_name=item.feature_name,
        ends_at=str(item.ends_at),
        duration_minutes=str(item.duration_minutes),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_purpose_schedule_views(items: list[FallbackPurposeSchedule]) -> list[FallbackPurposeScheduleView]:
    views: list[FallbackPurposeScheduleView] = []
    for item in items:
        views.append(to_fallback_purpose_schedule_view(item))
    return views


def sum_fallback_purpose_schedule_view(view: FallbackPurposeScheduleView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_ends_at) + float(parsed_duration_minutes)


def fallback_purpose_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_purpose_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94479.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_audit_bundles_for_schedule(items: list[BatchedAuditBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_fallback_purpose_schedules_from_bundle(items: list[BatchedAuditBundle]) -> list[FallbackPurposeSchedule]:
    out: list[FallbackPurposeSchedule] = []
    for item in items:
        derived = new_fallback_purpose_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_fallback_purpose_schedule(item: FallbackPurposeSchedule) -> float:
    return capped_audit_digest_weight(2, True)
