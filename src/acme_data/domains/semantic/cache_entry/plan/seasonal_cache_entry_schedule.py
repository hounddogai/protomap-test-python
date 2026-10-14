"""Seasonal cache entry schedules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalCacheEntryScheduleStatus(StrEnum):
    """Where a seasonal cache entry schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalCacheEntrySchedule:
    """A seasonal cache entry schedule as the cache entry team keeps it."""

    code: str
    name: str
    quantity: int
    created_at: int
    attributes: dict[str, str]
    summary: str
    capacity: int
    status: SeasonalCacheEntryScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCacheEntryScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalCacheEntryScheduleStatus) -> bool:
        match self.status:
            case SeasonalCacheEntryScheduleStatus.PROPOSED:
                match next_:
                    case SeasonalCacheEntryScheduleStatus.APPROVED | SeasonalCacheEntryScheduleStatus.REJECTED:
                        return True
                return False
            case SeasonalCacheEntryScheduleStatus.APPROVED:
                return next_ == SeasonalCacheEntryScheduleStatus.REJECTED or next_ == SeasonalCacheEntryScheduleStatus.WITHDRAWN
            case SeasonalCacheEntryScheduleStatus.REJECTED:
                return next_ == SeasonalCacheEntryScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalCacheEntryScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cache entry schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.created_at) + float(self.quantity), 2)

    def copy(self) -> SeasonalCacheEntrySchedule:
        return SeasonalCacheEntrySchedule(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            created_at=self.created_at,
            attributes=self.attributes,
            summary=self.summary,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_cache_entry_schedule(code: str, name: str) -> SeasonalCacheEntrySchedule:
    """Starts a seasonal cache entry schedule in status proposed."""
    return SeasonalCacheEntrySchedule(
        code=code,
        name=name,
        quantity=0,
        created_at=0,
        attributes={},
        summary="",
        capacity=0,
        status=SeasonalCacheEntryScheduleStatus.PROPOSED,
    )


class SeasonalCacheEntryScheduleRule(Protocol):
    """A rule a seasonal cache entry schedule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCacheEntrySchedule) -> list[str]: ...


@dataclass
class SeasonalCacheEntryScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalCacheEntrySchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class SeasonalCacheEntryScheduleSummaryLengthRule:
    max_length: int

    def check(self, item: SeasonalCacheEntrySchedule) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCacheEntryScheduleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalCacheEntrySchedule) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCacheEntryScheduleValidator:
    """Runs every rule of a seasonal cache entry schedule."""

    rules: list[SeasonalCacheEntryScheduleRule]

    def validate(self, item: SeasonalCacheEntrySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCacheEntrySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCacheEntrySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cache_entry_schedule_validator() -> SeasonalCacheEntryScheduleValidator:
    return SeasonalCacheEntryScheduleValidator(
        rules=[SeasonalCacheEntryScheduleAllowedCodeRule(allowed=[]), SeasonalCacheEntryScheduleSummaryLengthRule(max_length=3600), SeasonalCacheEntryScheduleQuantityRangeRule(min=120, max=255)],
    )


class SeasonalCacheEntryScheduleStore(Protocol):
    """Keeps seasonal cache entry schedules by code."""

    def find(self, code: str) -> SeasonalCacheEntrySchedule | None: ...

    def save(self, item: SeasonalCacheEntrySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCacheEntrySchedule]: ...


@dataclass
class MemorySeasonalCacheEntryScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCacheEntrySchedule]
    order: list[str]

    def find(self, code: str) -> SeasonalCacheEntrySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCacheEntrySchedule) -> None:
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

    def list(self) -> list[SeasonalCacheEntrySchedule]:
        out: list[SeasonalCacheEntrySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cache_entry_schedule_store() -> SeasonalCacheEntryScheduleStore:
    return MemorySeasonalCacheEntryScheduleStore(items={}, order=[])


@dataclass
class CachedSeasonalCacheEntryScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCacheEntryScheduleStore
    entries: dict[str, SeasonalCacheEntrySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCacheEntrySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCacheEntrySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCacheEntrySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCacheEntrySchedule]:
        return self.inner.list()


def new_cached_seasonal_cache_entry_schedule_store(
    inner: MemorySeasonalCacheEntryScheduleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCacheEntryScheduleStore:
    return CachedSeasonalCacheEntryScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCacheEntryScheduleQuery:
    """Selects seasonal cache entry schedules. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCacheEntrySchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCacheEntrySchedule]) -> list[SeasonalCacheEntrySchedule]:
        matched: list[SeasonalCacheEntrySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cache_entry_schedules(
    store: SeasonalCacheEntryScheduleStore,
    query: SeasonalCacheEntryScheduleQuery,
) -> list[SeasonalCacheEntrySchedule]:
    return query.apply(store.list())


@dataclass
class SeasonalCacheEntryScheduleView:
    """How screens and exports show a seasonal cache entry schedule."""

    code: str
    name_text: str
    quantity_text: str
    created_at: str
    summary: str
    capacity: str
    status_label: str


def to_seasonal_cache_entry_schedule_view(item: SeasonalCacheEntrySchedule) -> SeasonalCacheEntryScheduleView:
    return SeasonalCacheEntryScheduleView(
        code=item.code,
        name_text=item.name,
        quantity_text=str(item.quantity),
        created_at=str(item.created_at),
        summary=truncate(item.summary, 40),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cache_entry_schedule_views(
    items: list[SeasonalCacheEntrySchedule],
) -> list[SeasonalCacheEntryScheduleView]:
    views: list[SeasonalCacheEntryScheduleView] = []
    for item in items:
        views.append(to_seasonal_cache_entry_schedule_view(item))
    return views


def sum_seasonal_cache_entry_schedule_view(view: SeasonalCacheEntryScheduleView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_created_at = int(view.created_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_quantity) + float(parsed_created_at) + float(parsed_capacity)


@dataclass
class SeasonalCacheEntryScheduleManager:
    """Moves seasonal cache entry schedules through their life cycle and keeps a journal of what it did."""

    store: SeasonalCacheEntryScheduleStore
    validator: SeasonalCacheEntryScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCacheEntryScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cache entry schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCacheEntryScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_seasonal_cache_entry_schedule_manager(
    store: SeasonalCacheEntryScheduleStore,
    clock: Clock,
) -> SeasonalCacheEntryScheduleManager:
    return SeasonalCacheEntryScheduleManager(
        store=store,
        validator=default_seasonal_cache_entry_schedule_validator(),
        clock=clock,
        journal=[],
    )


def classify_seasonal_cache_entry_schedule(score: float) -> str:
    """Names the band a seasonal cache entry schedule score falls in."""
    if score < 3.7:
        return "minimal"
    if score < 10.3:
        return "medium"
    if score < 86.2:
        return "high"
    return "ok"


def seasonal_cache_entry_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_cache_entry_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_seasonal_cache_entry_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-cache-entry-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
