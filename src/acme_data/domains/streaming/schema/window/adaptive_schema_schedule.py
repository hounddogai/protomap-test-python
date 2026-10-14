"""Adaptive schema schedules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveSchemaScheduleStatus(StrEnum):
    """Where a adaptive schema schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveSchemaSchedule:
    """One adaptive schema schedule, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    grace_days: int
    capacity: int
    sequence: int
    contact_email: str
    starts_at: int
    batch_size: int
    budget: float
    expires_at: int
    status: AdaptiveSchemaScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSchemaScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSchemaScheduleStatus) -> bool:
        match self.status:
            case AdaptiveSchemaScheduleStatus.DRAFT:
                return next_ == AdaptiveSchemaScheduleStatus.PENDING
            case AdaptiveSchemaScheduleStatus.PENDING:
                match next_:
                    case AdaptiveSchemaScheduleStatus.ACTIVE | AdaptiveSchemaScheduleStatus.CLOSED:
                        return True
                return False
            case AdaptiveSchemaScheduleStatus.ACTIVE:
                return next_ == AdaptiveSchemaScheduleStatus.CLOSED
            case AdaptiveSchemaScheduleStatus.SUSPENDED:
                match next_:
                    case AdaptiveSchemaScheduleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveSchemaScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schema schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive schema schedule'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.batch_size) * float(self.expires_at), 2)

    def copy(self) -> AdaptiveSchemaSchedule:
        return AdaptiveSchemaSchedule(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            grace_days=self.grace_days,
            capacity=self.capacity,
            sequence=self.sequence,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            batch_size=self.batch_size,
            budget=self.budget,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_schema_schedule(code: str, title: str) -> AdaptiveSchemaSchedule:
    """Starts a adaptive schema schedule in status draft."""
    return AdaptiveSchemaSchedule(
        code=code,
        title=title,
        floor_value=0.0,
        grace_days=0,
        capacity=0,
        sequence=0,
        contact_email="",
        starts_at=0,
        batch_size=0,
        budget=0.0,
        expires_at=0,
        status=AdaptiveSchemaScheduleStatus.DRAFT,
    )


class AdaptiveSchemaScheduleRule(Protocol):
    """A rule a adaptive schema schedule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]: ...


@dataclass
class AdaptiveSchemaScheduleContactEmailLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaScheduleTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSchemaScheduleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaScheduleRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSchemaScheduleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSchemaScheduleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveSchemaSchedule) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveSchemaScheduleValidator:
    """Runs every rule of a adaptive schema schedule."""

    rules: list[AdaptiveSchemaScheduleRule]

    def validate(self, item: AdaptiveSchemaSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSchemaSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSchemaSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_schema_schedule_validator() -> AdaptiveSchemaScheduleValidator:
    return AdaptiveSchemaScheduleValidator(
        rules=[AdaptiveSchemaScheduleContactEmailLengthRule(max_length=120), AdaptiveSchemaScheduleTitleLengthRule(max_length=32), AdaptiveSchemaScheduleRequiredCodeRule(message="adaptive schema schedule needs a value"), AdaptiveSchemaScheduleRequiredTitleRule(message="adaptive schema schedule needs a value"), AdaptiveSchemaScheduleFloorValueRangeRule(min=8.2, max=4529.0), AdaptiveSchemaScheduleCapacityRangeRule(min=120, max=1000)],
    )


class AdaptiveSchemaScheduleStore(Protocol):
    """Keeps adaptive schema schedules by code."""

    def find(self, code: str) -> AdaptiveSchemaSchedule | None: ...

    def save(self, item: AdaptiveSchemaSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSchemaSchedule]: ...


@dataclass
class MemoryAdaptiveSchemaScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSchemaSchedule]
    order: list[str]

    def find(self, code: str) -> AdaptiveSchemaSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSchemaSchedule) -> None:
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

    def list(self) -> list[AdaptiveSchemaSchedule]:
        out: list[AdaptiveSchemaSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schema_schedule_store() -> AdaptiveSchemaScheduleStore:
    return MemoryAdaptiveSchemaScheduleStore(items={}, order=[])


@dataclass
class CachedAdaptiveSchemaScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSchemaScheduleStore
    entries: dict[str, AdaptiveSchemaSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSchemaSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSchemaSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSchemaSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSchemaSchedule]:
        return self.inner.list()


def new_cached_adaptive_schema_schedule_store(
    inner: MemoryAdaptiveSchemaScheduleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSchemaScheduleStore:
    return CachedAdaptiveSchemaScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSchemaScheduleQuery:
    """Selects adaptive schema schedules. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSchemaSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSchemaSchedule]) -> list[AdaptiveSchemaSchedule]:
        matched: list[AdaptiveSchemaSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schema_schedules(
    store: AdaptiveSchemaScheduleStore,
    query: AdaptiveSchemaScheduleQuery,
) -> list[AdaptiveSchemaSchedule]:
    return query.apply(store.list())


@dataclass
class AdaptiveSchemaScheduleView:
    """How screens and exports show a adaptive schema schedule."""

    code: str
    title: str
    floor_value: str
    grace_days: str
    capacity: str
    sequence_text: str
    contact_email: str
    starts_at: str
    batch_size: str
    budget: str
    expires_at: str
    status_label: str


def to_adaptive_schema_schedule_view(item: AdaptiveSchemaSchedule) -> AdaptiveSchemaScheduleView:
    return AdaptiveSchemaScheduleView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        grace_days=str(item.grace_days),
        capacity=str(item.capacity),
        sequence_text=str(item.sequence),
        contact_email=item.contact_email,
        starts_at=str(item.starts_at),
        batch_size=str(item.batch_size),
        budget=format(item.budget, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schema_schedule_views(items: list[AdaptiveSchemaSchedule]) -> list[AdaptiveSchemaScheduleView]:
    views: list[AdaptiveSchemaScheduleView] = []
    for item in items:
        views.append(to_adaptive_schema_schedule_view(item))
    return views


def sum_adaptive_schema_schedule_view(view: AdaptiveSchemaScheduleView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_grace_days = int(view.grace_days)
    parsed_capacity = int(view.capacity)
    return parsed_floor_value + float(parsed_grace_days) + float(parsed_capacity)


@dataclass
class AdaptiveSchemaScheduleReport:
    """Totals of adaptive schema schedules by title."""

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


def build_adaptive_schema_schedule_report(
    title: str,
    items: list[AdaptiveSchemaSchedule],
    clock: Clock,
) -> AdaptiveSchemaScheduleReport:
    groups: dict[str, list[AdaptiveSchemaSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveSchemaSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return AdaptiveSchemaScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveSchemaScheduleManager:
    """Moves adaptive schema schedules through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSchemaScheduleStore
    validator: AdaptiveSchemaScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSchemaScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive schema schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSchemaScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_schema_schedule_manager(
    store: AdaptiveSchemaScheduleStore,
    clock: Clock,
) -> AdaptiveSchemaScheduleManager:
    return AdaptiveSchemaScheduleManager(
        store=store,
        validator=default_adaptive_schema_schedule_validator(),
        clock=clock,
        journal=[],
    )


def normalize_adaptive_schema_schedule_code(code: str) -> str:
    """Puts a adaptive schema schedule code in its canonical ASS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASS-"):
        return clean
    return f"ASS-{clean.replace(' ', '-')}"


def adaptive_schema_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
