"""Fallback incident schedules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackIncidentScheduleStatus(StrEnum):
    """Where a fallback incident schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackIncidentSchedule:
    """A fallback incident schedule as the incident team keeps it."""

    code: str
    label: str
    ceiling: float
    rate: float
    cost: float
    region: str
    starts_at: int
    segment: str
    accuracy: float
    drift: float
    status: FallbackIncidentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIncidentScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackIncidentScheduleStatus) -> bool:
        match self.status:
            case FallbackIncidentScheduleStatus.IDLE:
                return next_ == FallbackIncidentScheduleStatus.DRAINING
            case FallbackIncidentScheduleStatus.WARMING:
                match next_:
                    case FallbackIncidentScheduleStatus.DRAINING:
                        return True
                return False
            case FallbackIncidentScheduleStatus.READY:
                match next_:
                    case FallbackIncidentScheduleStatus.STOPPED:
                        return True
                return False
            case FallbackIncidentScheduleStatus.DRAINING:
                return next_ == FallbackIncidentScheduleStatus.STOPPED
        return False

    def move_to(self, next_: FallbackIncidentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback incident schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.cost * self.rate, 2)

    def copy(self) -> FallbackIncidentSchedule:
        return FallbackIncidentSchedule(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            rate=self.rate,
            cost=self.cost,
            region=self.region,
            starts_at=self.starts_at,
            segment=self.segment,
            accuracy=self.accuracy,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_incident_schedule(code: str, label: str) -> FallbackIncidentSchedule:
    """Starts a fallback incident schedule in status idle."""
    return FallbackIncidentSchedule(
        code=code,
        label=label,
        ceiling=0.0,
        rate=0.0,
        cost=0.0,
        region="",
        starts_at=0,
        segment="",
        accuracy=0.0,
        drift=0.0,
        status=FallbackIncidentScheduleStatus.IDLE,
    )


class FallbackIncidentScheduleRule(Protocol):
    """A rule a fallback incident schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackIncidentSchedule) -> list[str]: ...


@dataclass
class FallbackIncidentScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackIncidentSchedule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackIncidentScheduleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIncidentSchedule) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class FallbackIncidentScheduleLabelLengthRule:
    max_length: int

    def check(self, item: FallbackIncidentSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIncidentScheduleSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackIncidentSchedule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIncidentScheduleRequiredLabelRule:
    message: str

    def check(self, item: FallbackIncidentSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIncidentScheduleValidator:
    """Runs every rule of a fallback incident schedule."""

    rules: list[FallbackIncidentScheduleRule]

    def validate(self, item: FallbackIncidentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackIncidentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackIncidentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_incident_schedule_validator() -> FallbackIncidentScheduleValidator:
    return FallbackIncidentScheduleValidator(
        rules=[FallbackIncidentScheduleRateRangeRule(min=0.5, max=851.3), FallbackIncidentScheduleStartsAtRangeRule(min=3600, max=86400), FallbackIncidentScheduleLabelLengthRule(max_length=80), FallbackIncidentScheduleSegmentLengthRule(max_length=255), FallbackIncidentScheduleRequiredLabelRule(message="fallback incident schedule needs a value")],
    )


class FallbackIncidentScheduleStore(Protocol):
    """Keeps fallback incident schedules by code."""

    def find(self, code: str) -> FallbackIncidentSchedule | None: ...

    def save(self, item: FallbackIncidentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackIncidentSchedule]: ...


@dataclass
class MemoryFallbackIncidentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackIncidentSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackIncidentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackIncidentSchedule) -> None:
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

    def list(self) -> list[FallbackIncidentSchedule]:
        out: list[FallbackIncidentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_incident_schedule_store() -> FallbackIncidentScheduleStore:
    return MemoryFallbackIncidentScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackIncidentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackIncidentScheduleStore
    entries: dict[str, FallbackIncidentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackIncidentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackIncidentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackIncidentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackIncidentSchedule]:
        return self.inner.list()


def new_cached_fallback_incident_schedule_store(
    inner: MemoryFallbackIncidentScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackIncidentScheduleStore:
    return CachedFallbackIncidentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackIncidentScheduleQuery:
    """Selects fallback incident schedules. Empty fields match all."""

    region: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackIncidentSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackIncidentSchedule]) -> list[FallbackIncidentSchedule]:
        matched: list[FallbackIncidentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_incident_schedules(
    store: FallbackIncidentScheduleStore,
    query: FallbackIncidentScheduleQuery,
) -> list[FallbackIncidentSchedule]:
    return query.apply(store.list())


@dataclass
class FallbackIncidentScheduleView:
    """How screens and exports show a fallback incident schedule."""

    code: str
    label: str
    ceiling_text: str
    rate: str
    cost_text: str
    region: str
    starts_at: str
    segment: str
    accuracy_text: str
    drift: str
    status_label: str


def to_fallback_incident_schedule_view(item: FallbackIncidentSchedule) -> FallbackIncidentScheduleView:
    return FallbackIncidentScheduleView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        region=truncate(item.region, 64),
        starts_at=str(item.starts_at),
        segment=item.segment,
        accuracy_text=format(item.accuracy, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_incident_schedule_views(
    items: list[FallbackIncidentSchedule],
) -> list[FallbackIncidentScheduleView]:
    views: list[FallbackIncidentScheduleView] = []
    for item in items:
        views.append(to_fallback_incident_schedule_view(item))
    return views


def sum_fallback_incident_schedule_view(view: FallbackIncidentScheduleView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_rate = float(view.rate)
    parsed_cost = float(view.cost_text)
    return parsed_ceiling + parsed_rate + parsed_cost


@dataclass
class FallbackIncidentScheduleDesk:
    """Moves fallback incident schedules through their life cycle and keeps a journal of what it did."""

    store: FallbackIncidentScheduleStore
    validator: FallbackIncidentScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackIncidentScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback incident schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackIncidentScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_incident_schedule_desk(
    store: FallbackIncidentScheduleStore,
    clock: Clock,
) -> FallbackIncidentScheduleDesk:
    return FallbackIncidentScheduleDesk(
        store=store,
        validator=default_fallback_incident_schedule_validator(),
        clock=clock,
        journal=[],
    )


def probe_fallback_incident_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-incident-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_incident_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_fallback_incident_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
