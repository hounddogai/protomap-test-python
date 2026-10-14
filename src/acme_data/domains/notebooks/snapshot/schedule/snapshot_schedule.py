"""Snapshot schedules: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SnapshotScheduleStatus(StrEnum):
    """Where a snapshot schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotSchedule:
    """One snapshot schedule, with what the planners need to act on it."""

    code: str
    title: str
    pinned: bool
    partition: str
    rate: float
    phone: str
    segment: str
    discount: float
    grace_days: int
    description: str
    status: SnapshotScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotScheduleStatus) -> bool:
        match self.status:
            case SnapshotScheduleStatus.NEW:
                match next_:
                    case SnapshotScheduleStatus.FAILED:
                        return True
                return False
            case SnapshotScheduleStatus.QUEUED:
                match next_:
                    case SnapshotScheduleStatus.RUNNING | SnapshotScheduleStatus.FAILED:
                        return True
                return False
            case SnapshotScheduleStatus.RUNNING:
                return next_ == SnapshotScheduleStatus.DONE
            case SnapshotScheduleStatus.DONE:
                return next_ == SnapshotScheduleStatus.FAILED
        return False

    def move_to(self, next_: SnapshotScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'snapshot schedule'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.discount + float(self.grace_days), 2)

    def copy(self) -> SnapshotSchedule:
        return SnapshotSchedule(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            partition=self.partition,
            rate=self.rate,
            phone=self.phone,
            segment=self.segment,
            discount=self.discount,
            grace_days=self.grace_days,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_snapshot_schedule(code: str, title: str) -> SnapshotSchedule:
    """Starts a snapshot schedule in status new."""
    return SnapshotSchedule(
        code=code,
        title=title,
        pinned=False,
        partition="",
        rate=0.0,
        phone="",
        segment="",
        discount=0.0,
        grace_days=0,
        description="",
        status=SnapshotScheduleStatus.NEW,
    )


class SnapshotScheduleRule(Protocol):
    """A rule a snapshot schedule must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotSchedule) -> list[str]: ...


@dataclass
class SnapshotScheduleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotSchedule) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class SnapshotSchedulePinnedGuardRule:
    limit: float

    def check(self, item: SnapshotSchedule) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class SnapshotScheduleRequiredPartitionRule:
    message: str

    def check(self, item: SnapshotSchedule) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotSchedule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotScheduleRequiredPhoneRule:
    message: str

    def check(self, item: SnapshotSchedule) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotScheduleValidator:
    """Runs every rule of a snapshot schedule."""

    rules: list[SnapshotScheduleRule]

    def validate(self, item: SnapshotSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_schedule_validator() -> SnapshotScheduleValidator:
    return SnapshotScheduleValidator(
        rules=[SnapshotScheduleDiscountRangeRule(min=7.3, max=960.2), SnapshotSchedulePinnedGuardRule(limit=7.8), SnapshotScheduleRequiredPartitionRule(message="snapshot schedule needs this field"), SnapshotScheduleRateRangeRule(min=1.3, max=4954.6), SnapshotScheduleRequiredPhoneRule(message="snapshot schedule needs this field")],
    )


class SnapshotScheduleStore(Protocol):
    """Keeps snapshot schedules by code."""

    def find(self, code: str) -> SnapshotSchedule | None: ...

    def save(self, item: SnapshotSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotSchedule]: ...


@dataclass
class MemorySnapshotScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotSchedule]
    order: list[str]

    def find(self, code: str) -> SnapshotSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotSchedule) -> None:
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

    def list(self) -> list[SnapshotSchedule]:
        out: list[SnapshotSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_schedule_store() -> SnapshotScheduleStore:
    return MemorySnapshotScheduleStore(items={}, order=[])


@dataclass
class CachedSnapshotScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotScheduleStore
    entries: dict[str, SnapshotSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotSchedule]:
        return self.inner.list()


def new_cached_snapshot_schedule_store(
    inner: MemorySnapshotScheduleStore,
    ttl: int,
    clock: Clock,
) -> SnapshotScheduleStore:
    return CachedSnapshotScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotScheduleQuery:
    """Selects snapshot schedules. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotSchedule]) -> list[SnapshotSchedule]:
        matched: list[SnapshotSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_schedules(store: SnapshotScheduleStore, query: SnapshotScheduleQuery) -> list[SnapshotSchedule]:
    return query.apply(store.list())


def merge_snapshot_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_snapshot_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
