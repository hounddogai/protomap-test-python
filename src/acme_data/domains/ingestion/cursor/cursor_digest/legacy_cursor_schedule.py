"""Legacy cursor schedules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCursorScheduleStatus(StrEnum):
    """Where a legacy cursor schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyCursorSchedule:
    """A legacy cursor schedule as the cursor team keeps it."""

    code: str
    name: str
    retries: int
    priority: int
    category: str
    quantity: int
    created_at: int
    owner_team: str
    ceiling: float
    status: LegacyCursorScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCursorScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyCursorScheduleStatus) -> bool:
        match self.status:
            case LegacyCursorScheduleStatus.PLANNED:
                match next_:
                    case LegacyCursorScheduleStatus.IN_PROGRESS | LegacyCursorScheduleStatus.CANCELLED:
                        return True
                return False
            case LegacyCursorScheduleStatus.SCHEDULED:
                match next_:
                    case LegacyCursorScheduleStatus.CANCELLED:
                        return True
                return False
            case LegacyCursorScheduleStatus.IN_PROGRESS:
                match next_:
                    case LegacyCursorScheduleStatus.COMPLETED:
                        return True
                return False
            case LegacyCursorScheduleStatus.COMPLETED:
                return next_ == LegacyCursorScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyCursorScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cursor schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy cursor schedule'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.created_at) - float(self.retries), 2)

    def copy(self) -> LegacyCursorSchedule:
        return LegacyCursorSchedule(
            code=self.code,
            name=self.name,
            retries=self.retries,
            priority=self.priority,
            category=self.category,
            quantity=self.quantity,
            created_at=self.created_at,
            owner_team=self.owner_team,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_cursor_schedule(code: str, name: str) -> LegacyCursorSchedule:
    """Starts a legacy cursor schedule in status planned."""
    return LegacyCursorSchedule(
        code=code,
        name=name,
        retries=0,
        priority=0,
        category="",
        quantity=0,
        created_at=0,
        owner_team="",
        ceiling=0.0,
        status=LegacyCursorScheduleStatus.PLANNED,
    )


class LegacyCursorScheduleRule(Protocol):
    """A rule a legacy cursor schedule must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCursorSchedule) -> list[str]: ...


@dataclass
class LegacyCursorScheduleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCursorSchedule) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCursorScheduleRequiredNameRule:
    message: str

    def check(self, item: LegacyCursorSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCursorScheduleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyCursorSchedule) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCursorScheduleValidator:
    """Runs every rule of a legacy cursor schedule."""

    rules: list[LegacyCursorScheduleRule]

    def validate(self, item: LegacyCursorSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCursorSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCursorSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cursor_schedule_validator() -> LegacyCursorScheduleValidator:
    return LegacyCursorScheduleValidator(
        rules=[LegacyCursorScheduleCreatedAtRangeRule(min=64, max=1000), LegacyCursorScheduleRequiredNameRule(message="legacy cursor schedule needs an entry"), LegacyCursorScheduleOwnerTeamLengthRule(max_length=3600)],
    )


class LegacyCursorScheduleStore(Protocol):
    """Keeps legacy cursor schedules by code."""

    def find(self, code: str) -> LegacyCursorSchedule | None: ...

    def save(self, item: LegacyCursorSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCursorSchedule]: ...


@dataclass
class MemoryLegacyCursorScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCursorSchedule]
    order: list[str]

    def find(self, code: str) -> LegacyCursorSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCursorSchedule) -> None:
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

    def list(self) -> list[LegacyCursorSchedule]:
        out: list[LegacyCursorSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cursor_schedule_store() -> LegacyCursorScheduleStore:
    return MemoryLegacyCursorScheduleStore(items={}, order=[])


@dataclass
class CachedLegacyCursorScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCursorScheduleStore
    entries: dict[str, LegacyCursorSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCursorSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCursorSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCursorSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCursorSchedule]:
        return self.inner.list()


def new_cached_legacy_cursor_schedule_store(
    inner: MemoryLegacyCursorScheduleStore,
    ttl: int,
    clock: Clock,
) -> LegacyCursorScheduleStore:
    return CachedLegacyCursorScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCursorScheduleQuery:
    """Selects legacy cursor schedules. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCursorSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCursorSchedule]) -> list[LegacyCursorSchedule]:
        matched: list[LegacyCursorSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cursor_schedules(
    store: LegacyCursorScheduleStore,
    query: LegacyCursorScheduleQuery,
) -> list[LegacyCursorSchedule]:
    return query.apply(store.list())


@dataclass
class LegacyCursorScheduleReport:
    """Totals of legacy cursor schedules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_cursor_schedule_report(
    title: str,
    items: list[LegacyCursorSchedule],
    clock: Clock,
) -> LegacyCursorScheduleReport:
    groups: dict[str, list[LegacyCursorSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCursorSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return LegacyCursorScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCursorScheduleService:
    """Moves legacy cursor schedules through their life cycle and keeps a journal of what it did."""

    store: LegacyCursorScheduleStore
    validator: LegacyCursorScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCursorScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy cursor schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCursorScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_cursor_schedule_service(
    store: LegacyCursorScheduleStore,
    clock: Clock,
) -> LegacyCursorScheduleService:
    return LegacyCursorScheduleService(
        store=store,
        validator=default_legacy_cursor_schedule_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_cursor_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-cursor-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_cursor_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_cursor_schedule(score: float) -> str:
    """Names the band a legacy cursor schedule score falls in."""
    if score < 49.6:
        return "critical"
    if score < 96.9:
        return "watch"
    return "ok"
