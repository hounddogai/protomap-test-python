"""Pending domain schedules: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.window.legacy_steward_schedule import (
    LegacyStewardSchedule,
    normalize_legacy_steward_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingDomainScheduleStatus(StrEnum):
    """Where a pending domain schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingDomainSchedule:
    """A pending domain schedule as the domain team keeps it."""

    code: str
    name: str
    maximum: float
    channel: str
    column: str
    priority: int
    status: PendingDomainScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainScheduleStatus) -> bool:
        match self.status:
            case PendingDomainScheduleStatus.OPEN:
                match next_:
                    case PendingDomainScheduleStatus.REOPENED | PendingDomainScheduleStatus.ARCHIVED:
                        return True
                return False
            case PendingDomainScheduleStatus.IN_REVIEW:
                match next_:
                    case PendingDomainScheduleStatus.RESOLVED | PendingDomainScheduleStatus.REOPENED:
                        return True
                return False
            case PendingDomainScheduleStatus.RESOLVED:
                match next_:
                    case PendingDomainScheduleStatus.REOPENED:
                        return True
                return False
            case PendingDomainScheduleStatus.REOPENED:
                return next_ == PendingDomainScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingDomainScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.priority) + self.maximum, 2)

    def copy(self) -> PendingDomainSchedule:
        return PendingDomainSchedule(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            channel=self.channel,
            column=self.column,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_domain_schedule(code: str, name: str) -> PendingDomainSchedule:
    """Starts a pending domain schedule in status open."""
    return PendingDomainSchedule(
        code=code,
        name=name,
        maximum=0.0,
        channel="",
        column="",
        priority=0,
        status=PendingDomainScheduleStatus.OPEN,
    )


class PendingDomainScheduleRule(Protocol):
    """A rule a pending domain schedule must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainSchedule) -> list[str]: ...


@dataclass
class PendingDomainScheduleRequiredCodeRule:
    message: str

    def check(self, item: PendingDomainSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainScheduleRequiredChannelRule:
    message: str

    def check(self, item: PendingDomainSchedule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainSchedulePriorityRangeRule:
    min: int
    max: int

    def check(self, item: PendingDomainSchedule) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDomainScheduleValidator:
    """Runs every rule of a pending domain schedule."""

    rules: list[PendingDomainScheduleRule]

    def validate(self, item: PendingDomainSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDomainSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_schedule_validator() -> PendingDomainScheduleValidator:
    return PendingDomainScheduleValidator(
        rules=[PendingDomainScheduleRequiredCodeRule(message="pending domain schedule needs this field"), PendingDomainScheduleRequiredChannelRule(message="pending domain schedule needs this field"), PendingDomainSchedulePriorityRangeRule(min=16, max=32)],
    )


class PendingDomainScheduleStore(Protocol):
    """Keeps pending domain schedules by code."""

    def find(self, code: str) -> PendingDomainSchedule | None: ...

    def save(self, item: PendingDomainSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDomainSchedule]: ...


@dataclass
class MemoryPendingDomainScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDomainSchedule]
    order: list[str]

    def find(self, code: str) -> PendingDomainSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDomainSchedule) -> None:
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

    def list(self) -> list[PendingDomainSchedule]:
        out: list[PendingDomainSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_domain_schedule_store() -> PendingDomainScheduleStore:
    return MemoryPendingDomainScheduleStore(items={}, order=[])


@dataclass
class CachedPendingDomainScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDomainScheduleStore
    entries: dict[str, PendingDomainSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDomainSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDomainSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDomainSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDomainSchedule]:
        return self.inner.list()


def new_cached_pending_domain_schedule_store(
    inner: MemoryPendingDomainScheduleStore,
    ttl: int,
    clock: Clock,
) -> PendingDomainScheduleStore:
    return CachedPendingDomainScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDomainScheduleQuery:
    """Selects pending domain schedules. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDomainSchedule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDomainSchedule]) -> list[PendingDomainSchedule]:
        matched: list[PendingDomainSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_domain_schedules(
    store: PendingDomainScheduleStore,
    query: PendingDomainScheduleQuery,
) -> list[PendingDomainSchedule]:
    return query.apply(store.list())


@dataclass
class PendingDomainScheduleView:
    """How screens and exports show a pending domain schedule."""

    code_text: str
    name: str
    maximum_text: str
    channel: str
    column: str
    priority: str
    status_label: str


def to_pending_domain_schedule_view(item: PendingDomainSchedule) -> PendingDomainScheduleView:
    return PendingDomainScheduleView(
        code_text=truncate(item.code, 40),
        name=truncate(item.name, 120),
        maximum_text=format(item.maximum, ".2f"),
        channel=truncate(item.channel, 120),
        column=item.column,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_pending_domain_schedule_views(items: list[PendingDomainSchedule]) -> list[PendingDomainScheduleView]:
    views: list[PendingDomainScheduleView] = []
    for item in items:
        views.append(to_pending_domain_schedule_view(item))
    return views


def sum_pending_domain_schedule_view(view: PendingDomainScheduleView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_priority = int(view.priority)
    return parsed_maximum + float(parsed_priority)


@dataclass
class PendingDomainScheduleReport:
    """Totals of pending domain schedules by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_domain_schedule_report(
    title: str,
    items: list[PendingDomainSchedule],
    clock: Clock,
) -> PendingDomainScheduleReport:
    groups: dict[str, list[PendingDomainSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDomainSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return PendingDomainScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_domain_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def pending_domain_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_steward_schedules_for_schedule(items: list[LegacyStewardSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_pending_domain_schedules_from_schedule(
    items: list[LegacyStewardSchedule],
) -> list[PendingDomainSchedule]:
    out: list[PendingDomainSchedule] = []
    for item in items:
        derived = new_pending_domain_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_pending_domain_schedule(item: PendingDomainSchedule) -> str:
    return normalize_legacy_steward_schedule_code(item.code)
