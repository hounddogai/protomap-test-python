"""Scheduled consumer lag cycles: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.default_consumer_lag_checkpoint import (
    default_consumer_lag_checkpoint_bucket,
)
from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.default_consumer_lag_estimate import (
    DefaultConsumerLagEstimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledConsumerLagCycleStatus(StrEnum):
    """Where a scheduled consumer lag cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledConsumerLagCycle:
    """One scheduled consumer lag cycle, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    column: str
    duration_minutes: int
    status: ScheduledConsumerLagCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsumerLagCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsumerLagCycleStatus) -> bool:
        match self.status:
            case ScheduledConsumerLagCycleStatus.OPEN:
                match next_:
                    case ScheduledConsumerLagCycleStatus.REOPENED:
                        return True
                return False
            case ScheduledConsumerLagCycleStatus.IN_REVIEW:
                match next_:
                    case ScheduledConsumerLagCycleStatus.ARCHIVED:
                        return True
                return False
            case ScheduledConsumerLagCycleStatus.RESOLVED:
                return next_ == ScheduledConsumerLagCycleStatus.REOPENED
            case ScheduledConsumerLagCycleStatus.REOPENED:
                return next_ == ScheduledConsumerLagCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledConsumerLagCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consumer lag cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.duration_minutes), 2)

    def copy(self) -> ScheduledConsumerLagCycle:
        return ScheduledConsumerLagCycle(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            column=self.column,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_consumer_lag_cycle(code: str, name: str) -> ScheduledConsumerLagCycle:
    """Starts a scheduled consumer lag cycle in status open."""
    return ScheduledConsumerLagCycle(
        code=code,
        name=name,
        freshness_hours=0,
        column="",
        duration_minutes=0,
        status=ScheduledConsumerLagCycleStatus.OPEN,
    )


class ScheduledConsumerLagCycleRule(Protocol):
    """A rule a scheduled consumer lag cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledConsumerLagCycle) -> list[str]: ...


@dataclass
class ScheduledConsumerLagCycleNameLengthRule:
    max_length: int

    def check(self, item: ScheduledConsumerLagCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConsumerLagCycleRequiredNameRule:
    message: str

    def check(self, item: ScheduledConsumerLagCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledConsumerLagCycleColumnLengthRule:
    max_length: int

    def check(self, item: ScheduledConsumerLagCycle) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConsumerLagCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledConsumerLagCycle) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledConsumerLagCycleValidator:
    """Runs every rule of a scheduled consumer lag cycle."""

    rules: list[ScheduledConsumerLagCycleRule]

    def validate(self, item: ScheduledConsumerLagCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledConsumerLagCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledConsumerLagCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_consumer_lag_cycle_validator() -> ScheduledConsumerLagCycleValidator:
    return ScheduledConsumerLagCycleValidator(
        rules=[ScheduledConsumerLagCycleNameLengthRule(max_length=16), ScheduledConsumerLagCycleRequiredNameRule(message="scheduled consumer lag cycle needs an entry"), ScheduledConsumerLagCycleColumnLengthRule(max_length=32), ScheduledConsumerLagCycleDurationMinutesRangeRule(min=86400, max=86400)],
    )


class ScheduledConsumerLagCycleStore(Protocol):
    """Keeps scheduled consumer lag cycles by code."""

    def find(self, code: str) -> ScheduledConsumerLagCycle | None: ...

    def save(self, item: ScheduledConsumerLagCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsumerLagCycle]: ...


@dataclass
class MemoryScheduledConsumerLagCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsumerLagCycle]
    order: list[str]

    def find(self, code: str) -> ScheduledConsumerLagCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsumerLagCycle) -> None:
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

    def list(self) -> list[ScheduledConsumerLagCycle]:
        out: list[ScheduledConsumerLagCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consumer_lag_cycle_store() -> ScheduledConsumerLagCycleStore:
    return MemoryScheduledConsumerLagCycleStore(items={}, order=[])


@dataclass
class CachedScheduledConsumerLagCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsumerLagCycleStore
    entries: dict[str, ScheduledConsumerLagCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsumerLagCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsumerLagCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsumerLagCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsumerLagCycle]:
        return self.inner.list()


def new_cached_scheduled_consumer_lag_cycle_store(
    inner: MemoryScheduledConsumerLagCycleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsumerLagCycleStore:
    return CachedScheduledConsumerLagCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsumerLagCycleQuery:
    """Selects scheduled consumer lag cycles. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsumerLagCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsumerLagCycle]) -> list[ScheduledConsumerLagCycle]:
        matched: list[ScheduledConsumerLagCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consumer_lag_cycles(
    store: ScheduledConsumerLagCycleStore,
    query: ScheduledConsumerLagCycleQuery,
) -> list[ScheduledConsumerLagCycle]:
    return query.apply(store.list())


@dataclass
class ScheduledConsumerLagCycleCoordinator:
    """Moves scheduled consumer lag cycles through their life cycle and keeps a journal of what it did."""

    store: ScheduledConsumerLagCycleStore
    validator: ScheduledConsumerLagCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consumer lag cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledConsumerLagCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consumer lag cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledConsumerLagCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_scheduled_consumer_lag_cycle_coordinator(
    store: ScheduledConsumerLagCycleStore,
    clock: Clock,
) -> ScheduledConsumerLagCycleCoordinator:
    return ScheduledConsumerLagCycleCoordinator(
        store=store,
        validator=default_scheduled_consumer_lag_cycle_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_consumer_lag_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_consumer_lag_cycle(score: float) -> str:
    """Names the band a scheduled consumer lag cycle score falls in."""
    if score < 2.9:
        return "high"
    if score < 39.6:
        return "critical"
    if score < 79.5:
        return "ok"
    if score < 84.4:
        return "minimal"
    return "elevated"


def summarize_default_consumer_lag_estimates_for_cycle(items: list[DefaultConsumerLagEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_scheduled_consumer_lag_cycles_from_estimate(
    items: list[DefaultConsumerLagEstimate],
) -> list[ScheduledConsumerLagCycle]:
    out: list[ScheduledConsumerLagCycle] = []
    for item in items:
        derived = new_scheduled_consumer_lag_cycle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_scheduled_consumer_lag_cycle_extra(item: ScheduledConsumerLagCycle) -> str:
    return default_consumer_lag_checkpoint_bucket(item.net_exposure())
