"""Strict access request schedules: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.claim.audit_rule import AuditRule, normalize_audit_rule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class StrictAccessRequestScheduleStatus(StrEnum):
    """Where a strict access request schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictAccessRequestSchedule:
    """A strict access request schedule as the access request team keeps it."""

    code: str
    name: str
    notes: str
    summary: str
    source: str
    margin: float
    archived: bool
    model_id: str
    expires_at: int
    status: StrictAccessRequestScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAccessRequestScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictAccessRequestScheduleStatus) -> bool:
        match self.status:
            case StrictAccessRequestScheduleStatus.OPEN:
                return next_ == StrictAccessRequestScheduleStatus.REOPENED or next_ == StrictAccessRequestScheduleStatus.ARCHIVED
            case StrictAccessRequestScheduleStatus.IN_REVIEW:
                return next_ == StrictAccessRequestScheduleStatus.RESOLVED or next_ == StrictAccessRequestScheduleStatus.ARCHIVED
            case StrictAccessRequestScheduleStatus.RESOLVED:
                match next_:
                    case StrictAccessRequestScheduleStatus.REOPENED | StrictAccessRequestScheduleStatus.ARCHIVED:
                        return True
                return False
            case StrictAccessRequestScheduleStatus.REOPENED:
                return next_ == StrictAccessRequestScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictAccessRequestScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict access request schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'strict access request schedule'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.expires_at) * self.margin, 2)

    def copy(self) -> StrictAccessRequestSchedule:
        return StrictAccessRequestSchedule(
            code=self.code,
            name=self.name,
            notes=self.notes,
            summary=self.summary,
            source=self.source,
            margin=self.margin,
            archived=self.archived,
            model_id=self.model_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_access_request_schedule(code: str, name: str) -> StrictAccessRequestSchedule:
    """Starts a strict access request schedule in status open."""
    return StrictAccessRequestSchedule(
        code=code,
        name=name,
        notes="",
        summary="",
        source="",
        margin=0.0,
        archived=False,
        model_id="",
        expires_at=0,
        status=StrictAccessRequestScheduleStatus.OPEN,
    )


class StrictAccessRequestScheduleStore(Protocol):
    """Keeps strict access request schedules by code."""

    def find(self, code: str) -> StrictAccessRequestSchedule | None: ...

    def save(self, item: StrictAccessRequestSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAccessRequestSchedule]: ...


@dataclass
class MemoryStrictAccessRequestScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAccessRequestSchedule]
    order: list[str]

    def find(self, code: str) -> StrictAccessRequestSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAccessRequestSchedule) -> None:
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

    def list(self) -> list[StrictAccessRequestSchedule]:
        out: list[StrictAccessRequestSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_access_request_schedule_store() -> StrictAccessRequestScheduleStore:
    return MemoryStrictAccessRequestScheduleStore(items={}, order=[])


@dataclass
class CachedStrictAccessRequestScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAccessRequestScheduleStore
    entries: dict[str, StrictAccessRequestSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAccessRequestSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAccessRequestSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAccessRequestSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAccessRequestSchedule]:
        return self.inner.list()


def new_cached_strict_access_request_schedule_store(
    inner: MemoryStrictAccessRequestScheduleStore,
    ttl: int,
    clock: Clock,
) -> StrictAccessRequestScheduleStore:
    return CachedStrictAccessRequestScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAccessRequestScheduleQuery:
    """Selects strict access request schedules. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAccessRequestSchedule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAccessRequestSchedule]) -> list[StrictAccessRequestSchedule]:
        matched: list[StrictAccessRequestSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_access_request_schedules(
    store: StrictAccessRequestScheduleStore,
    query: StrictAccessRequestScheduleQuery,
) -> list[StrictAccessRequestSchedule]:
    return query.apply(store.list())


class StrictAccessRequestScheduleAdjuster(Protocol):
    """One step of the strict access request schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float: ...


@dataclass
class MinimumStrictAccessRequestScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictAccessRequestScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceStrictAccessRequestScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictAccessRequestScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictAccessRequestScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictAccessRequestScheduleExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: StrictAccessRequestSchedule, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class StrictAccessRequestScheduleEngine:
    """Runs the strict access request schedule steps in order and keeps a trace of each."""

    steps: list[StrictAccessRequestScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictAccessRequestSchedule) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictAccessRequestSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_access_request_schedule_engine(flags: Registry) -> StrictAccessRequestScheduleEngine:
    return StrictAccessRequestScheduleEngine(
        steps=[MinimumStrictAccessRequestScheduleAdjuster(minimum=27.4), TieredStrictAccessRequestScheduleAdjuster(bounds=[2617.0, 5751.0], rates=[0.89, 0.85]), SourceStrictAccessRequestScheduleAdjuster(factors={"west": 0.74, "north": 1.36, "central": 0.97}), RoundingStrictAccessRequestScheduleAdjuster(step=0.5), FlaggedStrictAccessRequestScheduleAdjuster(flags=flags, flag="strict-access-request-schedule-weighted", percent=3.7), StrictAccessRequestScheduleExpiresAtOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=4.6,
        ceiling=45149.4,
    )


def strict_access_request_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_access_request_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_audit_rules_for_schedule(items: list[AuditRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_strict_access_request_schedules_from_rule(items: list[AuditRule]) -> list[StrictAccessRequestSchedule]:
    out: list[StrictAccessRequestSchedule] = []
    for item in items:
        derived = new_strict_access_request_schedule(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_strict_access_request_schedule(item: StrictAccessRequestSchedule) -> str:
    return normalize_audit_rule_code(item.code)
