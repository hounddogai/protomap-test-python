"""Tiered rule set schedules: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredRuleSetScheduleStatus(StrEnum):
    """Where a tiered rule set schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredRuleSetSchedule:
    """One tiered rule set schedule, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    score: float
    sequence: int
    timezone: str
    external_ref: str
    floor_value: float
    capacity: int
    status: TieredRuleSetScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetScheduleStatus) -> bool:
        match self.status:
            case TieredRuleSetScheduleStatus.DRAFT:
                match next_:
                    case TieredRuleSetScheduleStatus.ACTIVE | TieredRuleSetScheduleStatus.SUSPENDED:
                        return True
                return False
            case TieredRuleSetScheduleStatus.PENDING:
                match next_:
                    case TieredRuleSetScheduleStatus.ACTIVE | TieredRuleSetScheduleStatus.CLOSED:
                        return True
                return False
            case TieredRuleSetScheduleStatus.ACTIVE:
                return next_ == TieredRuleSetScheduleStatus.CLOSED
            case TieredRuleSetScheduleStatus.SUSPENDED:
                return next_ == TieredRuleSetScheduleStatus.CLOSED
        return False

    def move_to(self, next_: TieredRuleSetScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered rule set schedule'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.floor_value * float(self.capacity), 2)

    def copy(self) -> TieredRuleSetSchedule:
        return TieredRuleSetSchedule(
            code=self.code,
            title=self.title,
            region=self.region,
            score=self.score,
            sequence=self.sequence,
            timezone=self.timezone,
            external_ref=self.external_ref,
            floor_value=self.floor_value,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_rule_set_schedule(code: str, title: str) -> TieredRuleSetSchedule:
    """Starts a tiered rule set schedule in status draft."""
    return TieredRuleSetSchedule(
        code=code,
        title=title,
        region="",
        score=0.0,
        sequence=0,
        timezone="",
        external_ref="",
        floor_value=0.0,
        capacity=0,
        status=TieredRuleSetScheduleStatus.DRAFT,
    )


class TieredRuleSetScheduleStore(Protocol):
    """Keeps tiered rule set schedules by code."""

    def find(self, code: str) -> TieredRuleSetSchedule | None: ...

    def save(self, item: TieredRuleSetSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRuleSetSchedule]: ...


@dataclass
class MemoryTieredRuleSetScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRuleSetSchedule]
    order: list[str]

    def find(self, code: str) -> TieredRuleSetSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRuleSetSchedule) -> None:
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

    def list(self) -> list[TieredRuleSetSchedule]:
        out: list[TieredRuleSetSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rule_set_schedule_store() -> TieredRuleSetScheduleStore:
    return MemoryTieredRuleSetScheduleStore(items={}, order=[])


@dataclass
class CachedTieredRuleSetScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRuleSetScheduleStore
    entries: dict[str, TieredRuleSetSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRuleSetSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRuleSetSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRuleSetSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRuleSetSchedule]:
        return self.inner.list()


def new_cached_tiered_rule_set_schedule_store(
    inner: MemoryTieredRuleSetScheduleStore,
    ttl: int,
    clock: Clock,
) -> TieredRuleSetScheduleStore:
    return CachedTieredRuleSetScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRuleSetScheduleQuery:
    """Selects tiered rule set schedules. Empty fields match all."""

    region: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRuleSetSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRuleSetSchedule]) -> list[TieredRuleSetSchedule]:
        matched: list[TieredRuleSetSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rule_set_schedules(
    store: TieredRuleSetScheduleStore,
    query: TieredRuleSetScheduleQuery,
) -> list[TieredRuleSetSchedule]:
    return query.apply(store.list())


def merge_tiered_rule_set_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_rule_set_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_tiered_rule_set_schedule(score: float) -> str:
    """Names the band a tiered rule set schedule score falls in."""
    if score < 17.8:
        return "elevated"
    if score < 48.6:
        return "low"
    return "high"


def tiered_rule_set_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
