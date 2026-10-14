"""Scheduled replay schedules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledReplayScheduleStatus(StrEnum):
    """Where a scheduled replay schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledReplaySchedule:
    """A scheduled replay schedule as the replay team keeps it."""

    code: str
    title: str
    ends_at: int
    batch_size: int
    archived: bool
    rate: float
    checksum: str
    status: ScheduledReplayScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledReplayScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledReplayScheduleStatus) -> bool:
        match self.status:
            case ScheduledReplayScheduleStatus.DRAFT:
                return next_ == ScheduledReplayScheduleStatus.ACTIVE or next_ == ScheduledReplayScheduleStatus.SUSPENDED
            case ScheduledReplayScheduleStatus.PENDING:
                return next_ == ScheduledReplayScheduleStatus.CLOSED
            case ScheduledReplayScheduleStatus.ACTIVE:
                return next_ == ScheduledReplayScheduleStatus.SUSPENDED or next_ == ScheduledReplayScheduleStatus.CLOSED
            case ScheduledReplayScheduleStatus.SUSPENDED:
                match next_:
                    case ScheduledReplayScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledReplayScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled replay schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.ends_at) + float(self.batch_size), 2)

    def copy(self) -> ScheduledReplaySchedule:
        return ScheduledReplaySchedule(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            archived=self.archived,
            rate=self.rate,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_replay_schedule(code: str, title: str) -> ScheduledReplaySchedule:
    """Starts a scheduled replay schedule in status draft."""
    return ScheduledReplaySchedule(
        code=code,
        title=title,
        ends_at=0,
        batch_size=0,
        archived=False,
        rate=0.0,
        checksum="",
        status=ScheduledReplayScheduleStatus.DRAFT,
    )


class ScheduledReplayScheduleRule(Protocol):
    """A rule a scheduled replay schedule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledReplaySchedule) -> list[str]: ...


@dataclass
class ScheduledReplayScheduleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledReplaySchedule) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledReplayScheduleRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledReplaySchedule) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledReplayScheduleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledReplaySchedule) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ScheduledReplayScheduleAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ScheduledReplaySchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is expired"]
        return []


@dataclass
class ScheduledReplayScheduleRequiredCodeRule:
    message: str

    def check(self, item: ScheduledReplaySchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledReplayScheduleValidator:
    """Runs every rule of a scheduled replay schedule."""

    rules: list[ScheduledReplayScheduleRule]

    def validate(self, item: ScheduledReplaySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledReplaySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledReplaySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_replay_schedule_validator() -> ScheduledReplayScheduleValidator:
    return ScheduledReplayScheduleValidator(
        rules=[ScheduledReplayScheduleEndsAtRangeRule(min=3600, max=86400), ScheduledReplayScheduleRequiredChecksumRule(message="scheduled replay schedule needs an entry"), ScheduledReplayScheduleBatchSizeRangeRule(min=80, max=80), ScheduledReplayScheduleAllowedChecksumRule(allowed=["seasonal", "adaptive", "manual"]), ScheduledReplayScheduleRequiredCodeRule(message="scheduled replay schedule needs this field")],
    )


class ScheduledReplayScheduleStore(Protocol):
    """Keeps scheduled replay schedules by code."""

    def find(self, code: str) -> ScheduledReplaySchedule | None: ...

    def save(self, item: ScheduledReplaySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledReplaySchedule]: ...


@dataclass
class MemoryScheduledReplayScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledReplaySchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledReplaySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledReplaySchedule) -> None:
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

    def list(self) -> list[ScheduledReplaySchedule]:
        out: list[ScheduledReplaySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_replay_schedule_store() -> ScheduledReplayScheduleStore:
    return MemoryScheduledReplayScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledReplayScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledReplayScheduleStore
    entries: dict[str, ScheduledReplaySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledReplaySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledReplaySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledReplaySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledReplaySchedule]:
        return self.inner.list()


def new_cached_scheduled_replay_schedule_store(
    inner: MemoryScheduledReplayScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledReplayScheduleStore:
    return CachedScheduledReplayScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledReplayScheduleQuery:
    """Selects scheduled replay schedules. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledReplaySchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledReplaySchedule]) -> list[ScheduledReplaySchedule]:
        matched: list[ScheduledReplaySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_replay_schedules(
    store: ScheduledReplayScheduleStore,
    query: ScheduledReplayScheduleQuery,
) -> list[ScheduledReplaySchedule]:
    return query.apply(store.list())


@dataclass
class ScheduledReplayScheduleView:
    """How screens and exports show a scheduled replay schedule."""

    code: str
    title: str
    ends_at: str
    batch_size: str
    archived: str
    rate: str
    checksum: str
    status_label: str


def to_scheduled_replay_schedule_view(item: ScheduledReplaySchedule) -> ScheduledReplayScheduleView:
    return ScheduledReplayScheduleView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        batch_size=str(item.batch_size),
        archived=f"{item.archived}",
        rate=format(item.rate, ".2f"),
        checksum=truncate(item.checksum, 64),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_replay_schedule_views(items: list[ScheduledReplaySchedule]) -> list[ScheduledReplayScheduleView]:
    views: list[ScheduledReplayScheduleView] = []
    for item in items:
        views.append(to_scheduled_replay_schedule_view(item))
    return views


def sum_scheduled_replay_schedule_view(view: ScheduledReplayScheduleView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_batch_size = int(view.batch_size)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + float(parsed_batch_size) + parsed_rate


@dataclass
class ScheduledReplayScheduleReport:
    """Totals of scheduled replay schedules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_scheduled_replay_schedule_report(
    title: str,
    items: list[ScheduledReplaySchedule],
    clock: Clock,
) -> ScheduledReplayScheduleReport:
    groups: dict[str, list[ScheduledReplaySchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledReplaySchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ScheduledReplayScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledReplayScheduleManager:
    """Moves scheduled replay schedules through their life cycle and keeps a journal of what it did."""

    store: ScheduledReplayScheduleStore
    validator: ScheduledReplayScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled replay schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledReplayScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled replay schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledReplayScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_replay_schedule_manager(
    store: ScheduledReplayScheduleStore,
    clock: Clock,
) -> ScheduledReplayScheduleManager:
    return ScheduledReplayScheduleManager(
        store=store,
        validator=default_scheduled_replay_schedule_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_replay_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_scheduled_replay_schedule(score: float) -> str:
    """Names the band a scheduled replay schedule score falls in."""
    if score < 21.8:
        return "minimal"
    if score < 58.1:
        return "critical"
    if score < 69.0:
        return "medium"
    return "low"
