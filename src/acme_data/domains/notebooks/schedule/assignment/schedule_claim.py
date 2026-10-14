"""Schedule claims: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ScheduleClaimStatus(StrEnum):
    """Where a schedule claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleClaim:
    """The record of a schedule claim and its current status."""

    code: str
    title: str
    channel: str
    partition: str
    limit: int
    status: ScheduleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleClaimStatus) -> bool:
        match self.status:
            case ScheduleClaimStatus.OPEN:
                match next_:
                    case ScheduleClaimStatus.IN_REVIEW | ScheduleClaimStatus.RESOLVED:
                        return True
                return False
            case ScheduleClaimStatus.IN_REVIEW:
                match next_:
                    case ScheduleClaimStatus.REOPENED | ScheduleClaimStatus.ARCHIVED:
                        return True
                return False
            case ScheduleClaimStatus.RESOLVED:
                return next_ == ScheduleClaimStatus.REOPENED or next_ == ScheduleClaimStatus.ARCHIVED
            case ScheduleClaimStatus.REOPENED:
                match next_:
                    case ScheduleClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schedule claim'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ScheduleClaim:
        return ScheduleClaim(
            code=self.code,
            title=self.title,
            channel=self.channel,
            partition=self.partition,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schedule_claim(code: str, title: str) -> ScheduleClaim:
    """Starts a schedule claim in status open."""
    return ScheduleClaim(code=code, title=title, channel="", partition="", limit=0, status=ScheduleClaimStatus.OPEN)


class ScheduleClaimStore(Protocol):
    """Keeps schedule claims by code."""

    def find(self, code: str) -> ScheduleClaim | None: ...

    def save(self, item: ScheduleClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleClaim]: ...


@dataclass
class MemoryScheduleClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleClaim]
    order: list[str]

    def find(self, code: str) -> ScheduleClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleClaim) -> None:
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

    def list(self) -> list[ScheduleClaim]:
        out: list[ScheduleClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_claim_store() -> ScheduleClaimStore:
    return MemoryScheduleClaimStore(items={}, order=[])


@dataclass
class CachedScheduleClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleClaimStore
    entries: dict[str, ScheduleClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleClaim]:
        return self.inner.list()


def new_cached_schedule_claim_store(inner: MemoryScheduleClaimStore, ttl: int, clock: Clock) -> ScheduleClaimStore:
    return CachedScheduleClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleClaimQuery:
    """Selects schedule claims. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleClaim]) -> list[ScheduleClaim]:
        matched: list[ScheduleClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_claims(store: ScheduleClaimStore, query: ScheduleClaimQuery) -> list[ScheduleClaim]:
    return query.apply(store.list())


class ScheduleClaimFactor(Protocol):
    """One step of the schedule claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleClaim, value: float) -> float: ...


@dataclass
class FlaggedScheduleClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduleClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelScheduleClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ScheduleClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduleClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduleClaimEngine:
    """Runs the schedule claim steps in order and keeps a trace of each."""

    steps: list[ScheduleClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleClaim) -> float:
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

    def evaluate_all(self, items: list[ScheduleClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_claim_engine(flags: Registry) -> ScheduleClaimEngine:
    return ScheduleClaimEngine(
        steps=[FlaggedScheduleClaimAdjuster(flags=flags, flag="schedule-claim-tiered", percent=6.4), CapScheduleClaimAdjuster(cap=36105.0), ChannelScheduleClaimAdjuster(factors={"retail": 0.79}), TieredScheduleClaimAdjuster(bounds=[5965.0, 8637.0, 9452.0], rates=[1.16, 0.95, 1.17])],
        trace=[],
        floor=4.9,
        ceiling=19042.6,
    )


def classify_schedule_claim(score: float) -> str:
    """Names the band a schedule claim score falls in."""
    if score < 29.0:
        return "watch"
    if score < 75.7:
        return "minimal"
    if score < 95.7:
        return "medium"
    return "high"


def schedule_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
