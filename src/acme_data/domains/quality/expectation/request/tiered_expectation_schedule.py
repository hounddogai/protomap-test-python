"""Tiered expectation schedules: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.audit.pending_profile_rollup import PendingProfileRollup
from acme_data.domains.quality.profile.audit.profile_quota import profile_quota_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredExpectationScheduleStatus(StrEnum):
    """Where a tiered expectation schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredExpectationSchedule:
    """A tiered expectation schedule as the expectation team keeps it."""

    code: str
    name: str
    window_days: int
    feature_name: str
    expires_at: int
    title: str
    label: str
    priority: int
    revision: int
    amount: float
    timezone: str
    status: TieredExpectationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationScheduleStatus) -> bool:
        match self.status:
            case TieredExpectationScheduleStatus.PLANNED:
                match next_:
                    case TieredExpectationScheduleStatus.COMPLETED | TieredExpectationScheduleStatus.CANCELLED:
                        return True
                return False
            case TieredExpectationScheduleStatus.SCHEDULED:
                return next_ == TieredExpectationScheduleStatus.COMPLETED
            case TieredExpectationScheduleStatus.IN_PROGRESS:
                match next_:
                    case TieredExpectationScheduleStatus.CANCELLED:
                        return True
                return False
            case TieredExpectationScheduleStatus.COMPLETED:
                return next_ == TieredExpectationScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: TieredExpectationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.expires_at) * float(self.revision), 2)

    def copy(self) -> TieredExpectationSchedule:
        return TieredExpectationSchedule(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            title=self.title,
            label=self.label,
            priority=self.priority,
            revision=self.revision,
            amount=self.amount,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_expectation_schedule(code: str, name: str) -> TieredExpectationSchedule:
    """Starts a tiered expectation schedule in status planned."""
    return TieredExpectationSchedule(
        code=code,
        name=name,
        window_days=0,
        feature_name="",
        expires_at=0,
        title="",
        label="",
        priority=0,
        revision=0,
        amount=0.0,
        timezone="",
        status=TieredExpectationScheduleStatus.PLANNED,
    )


class TieredExpectationScheduleRule(Protocol):
    """A rule a tiered expectation schedule must pass. Check returns its problems, or none."""

    def check(self, item: TieredExpectationSchedule) -> list[str]: ...


@dataclass
class TieredExpectationScheduleRequiredCodeRule:
    message: str

    def check(self, item: TieredExpectationSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExpectationScheduleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredExpectationSchedule) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredExpectationScheduleAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: TieredExpectationSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is inconsistent"]
        return []


@dataclass
class TieredExpectationScheduleValidator:
    """Runs every rule of a tiered expectation schedule."""

    rules: list[TieredExpectationScheduleRule]

    def validate(self, item: TieredExpectationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredExpectationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExpectationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_expectation_schedule_validator() -> TieredExpectationScheduleValidator:
    return TieredExpectationScheduleValidator(
        rules=[TieredExpectationScheduleRequiredCodeRule(message="tiered expectation schedule needs an entry"), TieredExpectationScheduleExpiresAtRangeRule(min=120, max=255), TieredExpectationScheduleAllowedTimezoneRule(allowed=["tiered", "strict", "global"])],
    )


class TieredExpectationScheduleStore(Protocol):
    """Keeps tiered expectation schedules by code."""

    def find(self, code: str) -> TieredExpectationSchedule | None: ...

    def save(self, item: TieredExpectationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExpectationSchedule]: ...


@dataclass
class MemoryTieredExpectationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExpectationSchedule]
    order: list[str]

    def find(self, code: str) -> TieredExpectationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExpectationSchedule) -> None:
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

    def list(self) -> list[TieredExpectationSchedule]:
        out: list[TieredExpectationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_expectation_schedule_store() -> TieredExpectationScheduleStore:
    return MemoryTieredExpectationScheduleStore(items={}, order=[])


@dataclass
class CachedTieredExpectationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExpectationScheduleStore
    entries: dict[str, TieredExpectationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExpectationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExpectationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExpectationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExpectationSchedule]:
        return self.inner.list()


def new_cached_tiered_expectation_schedule_store(
    inner: MemoryTieredExpectationScheduleStore,
    ttl: int,
    clock: Clock,
) -> TieredExpectationScheduleStore:
    return CachedTieredExpectationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExpectationScheduleQuery:
    """Selects tiered expectation schedules. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExpectationSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExpectationSchedule]) -> list[TieredExpectationSchedule]:
        matched: list[TieredExpectationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_expectation_schedules(
    store: TieredExpectationScheduleStore,
    query: TieredExpectationScheduleQuery,
) -> list[TieredExpectationSchedule]:
    return query.apply(store.list())


@dataclass
class TieredExpectationScheduleView:
    """How screens and exports show a tiered expectation schedule."""

    code: str
    name: str
    window_days: str
    feature_name: str
    expires_at_text: str
    title: str
    label: str
    priority: str
    revision: str
    amount: str
    timezone: str
    status_label: str


def to_tiered_expectation_schedule_view(item: TieredExpectationSchedule) -> TieredExpectationScheduleView:
    return TieredExpectationScheduleView(
        code=truncate(item.code, 120),
        name=item.name,
        window_days=str(item.window_days),
        feature_name=item.feature_name,
        expires_at_text=str(item.expires_at),
        title=item.title,
        label=item.label,
        priority=str(item.priority),
        revision=str(item.revision),
        amount=format(item.amount, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_expectation_schedule_views(
    items: list[TieredExpectationSchedule],
) -> list[TieredExpectationScheduleView]:
    views: list[TieredExpectationScheduleView] = []
    for item in items:
        views.append(to_tiered_expectation_schedule_view(item))
    return views


def sum_tiered_expectation_schedule_view(view: TieredExpectationScheduleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_expires_at = int(view.expires_at_text)
    parsed_priority = int(view.priority)
    return float(parsed_window_days) + float(parsed_expires_at) + float(parsed_priority)


def tiered_expectation_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_tiered_expectation_schedule_code(code: str) -> str:
    """Puts a tiered expectation schedule code in its canonical TES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TES-"):
        return clean
    return f"TES-{clean.replace(' ', '-')}"


def merge_tiered_expectation_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_expectation_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_pending_profile_rollups_for_schedule(items: list[PendingProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_tiered_expectation_schedules_from_rollup(
    items: list[PendingProfileRollup],
) -> list[TieredExpectationSchedule]:
    out: list[TieredExpectationSchedule] = []
    for item in items:
        derived = new_tiered_expectation_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_tiered_expectation_schedule(item: TieredExpectationSchedule) -> float:
    return profile_quota_weight(3, True)
