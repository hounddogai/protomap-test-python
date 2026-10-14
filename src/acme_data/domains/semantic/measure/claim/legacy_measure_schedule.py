"""Legacy measure schedules: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class LegacyMeasureScheduleStatus(StrEnum):
    """Where a legacy measure schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyMeasureSchedule:
    """A legacy measure schedule. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    channel: str
    tags: list[str]
    starts_at: int
    floor_value: float
    checksum: str
    batch_size: int
    attributes: dict[str, str]
    job_id: str
    status: LegacyMeasureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMeasureScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyMeasureScheduleStatus) -> bool:
        match self.status:
            case LegacyMeasureScheduleStatus.IDLE:
                match next_:
                    case LegacyMeasureScheduleStatus.WARMING | LegacyMeasureScheduleStatus.STOPPED:
                        return True
                return False
            case LegacyMeasureScheduleStatus.WARMING:
                match next_:
                    case LegacyMeasureScheduleStatus.READY | LegacyMeasureScheduleStatus.DRAINING:
                        return True
                return False
            case LegacyMeasureScheduleStatus.READY:
                match next_:
                    case LegacyMeasureScheduleStatus.STOPPED:
                        return True
                return False
            case LegacyMeasureScheduleStatus.DRAINING:
                match next_:
                    case LegacyMeasureScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMeasureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy measure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy measure schedule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.window_days) - float(self.batch_size), 2)

    def copy(self) -> LegacyMeasureSchedule:
        return LegacyMeasureSchedule(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            channel=self.channel,
            tags=self.tags,
            starts_at=self.starts_at,
            floor_value=self.floor_value,
            checksum=self.checksum,
            batch_size=self.batch_size,
            attributes=self.attributes,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_measure_schedule(code: str, name: str) -> LegacyMeasureSchedule:
    """Starts a legacy measure schedule in status idle."""
    return LegacyMeasureSchedule(
        code=code,
        name=name,
        window_days=0,
        channel="",
        tags=[],
        starts_at=0,
        floor_value=0.0,
        checksum="",
        batch_size=0,
        attributes={},
        job_id="",
        status=LegacyMeasureScheduleStatus.IDLE,
    )


class LegacyMeasureScheduleRule(Protocol):
    """A rule a legacy measure schedule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMeasureSchedule) -> list[str]: ...


@dataclass
class LegacyMeasureScheduleChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyMeasureSchedule) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMeasureScheduleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LegacyMeasureSchedule) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyMeasureScheduleRequiredCodeRule:
    message: str

    def check(self, item: LegacyMeasureSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureScheduleAllowedChannelRule:
    allowed: list[str]

    def check(self, item: LegacyMeasureSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is blocked"]
        return []


@dataclass
class LegacyMeasureScheduleValidator:
    """Runs every rule of a legacy measure schedule."""

    rules: list[LegacyMeasureScheduleRule]

    def validate(self, item: LegacyMeasureSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMeasureSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMeasureSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_measure_schedule_validator() -> LegacyMeasureScheduleValidator:
    return LegacyMeasureScheduleValidator(
        rules=[LegacyMeasureScheduleChecksumLengthRule(max_length=80), LegacyMeasureScheduleFloorValueRangeRule(min=2.1, max=4811.8), LegacyMeasureScheduleRequiredCodeRule(message="legacy measure schedule needs an entry"), LegacyMeasureScheduleAllowedChannelRule(allowed=[])],
    )


class LegacyMeasureScheduleStore(Protocol):
    """Keeps legacy measure schedules by code."""

    def find(self, code: str) -> LegacyMeasureSchedule | None: ...

    def save(self, item: LegacyMeasureSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMeasureSchedule]: ...


@dataclass
class MemoryLegacyMeasureScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMeasureSchedule]
    order: list[str]

    def find(self, code: str) -> LegacyMeasureSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMeasureSchedule) -> None:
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

    def list(self) -> list[LegacyMeasureSchedule]:
        out: list[LegacyMeasureSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_measure_schedule_store() -> LegacyMeasureScheduleStore:
    return MemoryLegacyMeasureScheduleStore(items={}, order=[])


@dataclass
class CachedLegacyMeasureScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMeasureScheduleStore
    entries: dict[str, LegacyMeasureSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMeasureSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMeasureSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMeasureSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMeasureSchedule]:
        return self.inner.list()


def new_cached_legacy_measure_schedule_store(
    inner: MemoryLegacyMeasureScheduleStore,
    ttl: int,
    clock: Clock,
) -> LegacyMeasureScheduleStore:
    return CachedLegacyMeasureScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMeasureScheduleQuery:
    """Selects legacy measure schedules. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMeasureSchedule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMeasureSchedule]) -> list[LegacyMeasureSchedule]:
        matched: list[LegacyMeasureSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_measure_schedules(
    store: LegacyMeasureScheduleStore,
    query: LegacyMeasureScheduleQuery,
) -> list[LegacyMeasureSchedule]:
    return query.apply(store.list())


def normalize_legacy_measure_schedule_code(code: str) -> str:
    """Puts a legacy measure schedule code in its canonical LMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMS-"):
        return clean
    return f"LMS-{clean.replace(' ', '-')}"


def legacy_measure_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def legacy_measure_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98966.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98966.0:
            break
        spent += amount
        accepted += 1
    return accepted
