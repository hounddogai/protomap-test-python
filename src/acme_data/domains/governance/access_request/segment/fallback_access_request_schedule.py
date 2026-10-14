"""Fallback access request schedules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackAccessRequestScheduleStatus(StrEnum):
    """Where a fallback access request schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackAccessRequestSchedule:
    """The record of a fallback access request schedule and its current status."""

    code: str
    name: str
    attempts: int
    pinned: bool
    floor_value: float
    label: str
    status: FallbackAccessRequestScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestScheduleStatus) -> bool:
        match self.status:
            case FallbackAccessRequestScheduleStatus.DRAFT:
                return next_ == FallbackAccessRequestScheduleStatus.PENDING
            case FallbackAccessRequestScheduleStatus.PENDING:
                match next_:
                    case FallbackAccessRequestScheduleStatus.ACTIVE:
                        return True
                return False
            case FallbackAccessRequestScheduleStatus.ACTIVE:
                match next_:
                    case FallbackAccessRequestScheduleStatus.SUSPENDED | FallbackAccessRequestScheduleStatus.CLOSED:
                        return True
                return False
            case FallbackAccessRequestScheduleStatus.SUSPENDED:
                return next_ == FallbackAccessRequestScheduleStatus.CLOSED
        return False

    def move_to(self, next_: FallbackAccessRequestScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(self.floor_value - float(self.attempts), 2)

    def copy(self) -> FallbackAccessRequestSchedule:
        return FallbackAccessRequestSchedule(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            pinned=self.pinned,
            floor_value=self.floor_value,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_access_request_schedule(code: str, name: str) -> FallbackAccessRequestSchedule:
    """Starts a fallback access request schedule in status draft."""
    return FallbackAccessRequestSchedule(
        code=code,
        name=name,
        attempts=0,
        pinned=False,
        floor_value=0.0,
        label="",
        status=FallbackAccessRequestScheduleStatus.DRAFT,
    )


class FallbackAccessRequestScheduleRule(Protocol):
    """A rule a fallback access request schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]: ...


@dataclass
class FallbackAccessRequestScheduleNameLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class FallbackAccessRequestScheduleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestSchedulePinnedGuardRule:
    limit: int

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackAccessRequestScheduleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestScheduleRequiredNameRule:
    message: str

    def check(self, item: FallbackAccessRequestSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestScheduleValidator:
    """Runs every rule of a fallback access request schedule."""

    rules: list[FallbackAccessRequestScheduleRule]

    def validate(self, item: FallbackAccessRequestSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAccessRequestSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_schedule_validator() -> FallbackAccessRequestScheduleValidator:
    return FallbackAccessRequestScheduleValidator(
        rules=[FallbackAccessRequestScheduleNameLengthRule(max_length=32), FallbackAccessRequestScheduleAllowedCodeRule(allowed=["weighted", "lenient", "rolling"]), FallbackAccessRequestScheduleAttemptsRangeRule(min=64, max=120), FallbackAccessRequestSchedulePinnedGuardRule(limit=86400), FallbackAccessRequestScheduleFloorValueRangeRule(min=9.3, max=4692.1), FallbackAccessRequestScheduleRequiredNameRule(message="fallback access request schedule needs a value")],
    )


class FallbackAccessRequestScheduleStore(Protocol):
    """Keeps fallback access request schedules by code."""

    def find(self, code: str) -> FallbackAccessRequestSchedule | None: ...

    def save(self, item: FallbackAccessRequestSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestSchedule]: ...


@dataclass
class MemoryFallbackAccessRequestScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestSchedule) -> None:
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

    def list(self) -> list[FallbackAccessRequestSchedule]:
        out: list[FallbackAccessRequestSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_schedule_store() -> FallbackAccessRequestScheduleStore:
    return MemoryFallbackAccessRequestScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestScheduleStore
    entries: dict[str, FallbackAccessRequestSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestSchedule]:
        return self.inner.list()


def new_cached_fallback_access_request_schedule_store(
    inner: MemoryFallbackAccessRequestScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestScheduleStore:
    return CachedFallbackAccessRequestScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestScheduleQuery:
    """Selects fallback access request schedules. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestSchedule]) -> list[FallbackAccessRequestSchedule]:
        matched: list[FallbackAccessRequestSchedule] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_schedules(
    store: FallbackAccessRequestScheduleStore,
    query: FallbackAccessRequestScheduleQuery,
) -> list[FallbackAccessRequestSchedule]:
    return query.apply(store.list())


@dataclass
class FallbackAccessRequestScheduleView:
    """How screens and exports show a fallback access request schedule."""

    code_text: str
    name: str
    attempts_text: str
    pinned: str
    floor_value: str
    label: str
    status_label: str


def to_fallback_access_request_schedule_view(
    item: FallbackAccessRequestSchedule,
) -> FallbackAccessRequestScheduleView:
    return FallbackAccessRequestScheduleView(
        code_text=item.code,
        name=item.name,
        attempts_text=str(item.attempts),
        pinned=f"{item.pinned}",
        floor_value=format(item.floor_value, ".2f"),
        label=truncate(item.label, 64),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_schedule_views(
    items: list[FallbackAccessRequestSchedule],
) -> list[FallbackAccessRequestScheduleView]:
    views: list[FallbackAccessRequestScheduleView] = []
    for item in items:
        views.append(to_fallback_access_request_schedule_view(item))
    return views


def sum_fallback_access_request_schedule_view(view: FallbackAccessRequestScheduleView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_attempts) + parsed_floor_value


@dataclass
class FallbackAccessRequestScheduleManager:
    """Moves fallback access request schedules through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestScheduleStore
    validator: FallbackAccessRequestScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_access_request_schedule_manager(
    store: FallbackAccessRequestScheduleStore,
    clock: Clock,
) -> FallbackAccessRequestScheduleManager:
    return FallbackAccessRequestScheduleManager(
        store=store,
        validator=default_fallback_access_request_schedule_validator(),
        clock=clock,
        journal=[],
    )


def merge_fallback_access_request_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_access_request_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
