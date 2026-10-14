"""Lenient incident schedules: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.variance.incident_digest import classify_incident_digest
from acme_data.domains.quality.incident.variance.incident_forecast import IncidentForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientIncidentScheduleStatus(StrEnum):
    """Where a lenient incident schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientIncidentSchedule:
    """A lenient incident schedule as the incident team keeps it."""

    code: str
    title: str
    approved: bool
    weight: float
    grace_days: int
    segment: str
    summary: str
    expires_at: int
    active: bool
    version: int
    status: LenientIncidentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientIncidentScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientIncidentScheduleStatus) -> bool:
        match self.status:
            case LenientIncidentScheduleStatus.CREATED:
                return next_ == LenientIncidentScheduleStatus.VALIDATED
            case LenientIncidentScheduleStatus.VALIDATED:
                match next_:
                    case LenientIncidentScheduleStatus.RETIRED:
                        return True
                return False
            case LenientIncidentScheduleStatus.PUBLISHED:
                return next_ == LenientIncidentScheduleStatus.RETIRED
        return False

    def move_to(self, next_: LenientIncidentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient incident schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.weight - float(self.expires_at), 2)

    def copy(self) -> LenientIncidentSchedule:
        return LenientIncidentSchedule(
            code=self.code,
            title=self.title,
            approved=self.approved,
            weight=self.weight,
            grace_days=self.grace_days,
            segment=self.segment,
            summary=self.summary,
            expires_at=self.expires_at,
            active=self.active,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_incident_schedule(code: str, title: str) -> LenientIncidentSchedule:
    """Starts a lenient incident schedule in status created."""
    return LenientIncidentSchedule(
        code=code,
        title=title,
        approved=False,
        weight=0.0,
        grace_days=0,
        segment="",
        summary="",
        expires_at=0,
        active=False,
        version=0,
        status=LenientIncidentScheduleStatus.CREATED,
    )


class LenientIncidentScheduleStore(Protocol):
    """Keeps lenient incident schedules by code."""

    def find(self, code: str) -> LenientIncidentSchedule | None: ...

    def save(self, item: LenientIncidentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientIncidentSchedule]: ...


@dataclass
class MemoryLenientIncidentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientIncidentSchedule]
    order: list[str]

    def find(self, code: str) -> LenientIncidentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientIncidentSchedule) -> None:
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

    def list(self) -> list[LenientIncidentSchedule]:
        out: list[LenientIncidentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_incident_schedule_store() -> LenientIncidentScheduleStore:
    return MemoryLenientIncidentScheduleStore(items={}, order=[])


@dataclass
class CachedLenientIncidentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientIncidentScheduleStore
    entries: dict[str, LenientIncidentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientIncidentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientIncidentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientIncidentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientIncidentSchedule]:
        return self.inner.list()


def new_cached_lenient_incident_schedule_store(
    inner: MemoryLenientIncidentScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientIncidentScheduleStore:
    return CachedLenientIncidentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientIncidentScheduleQuery:
    """Selects lenient incident schedules. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientIncidentSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientIncidentSchedule]) -> list[LenientIncidentSchedule]:
        matched: list[LenientIncidentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_incident_schedules(
    store: LenientIncidentScheduleStore,
    query: LenientIncidentScheduleQuery,
) -> list[LenientIncidentSchedule]:
    return query.apply(store.list())


@dataclass
class LenientIncidentScheduleReport:
    """Totals of lenient incident schedules by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_lenient_incident_schedule_report(
    title: str,
    items: list[LenientIncidentSchedule],
    clock: Clock,
) -> LenientIncidentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientIncidentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_incident_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-incident-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_incident_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39407.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39407.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_incident_schedule(score: float) -> str:
    """Names the band a lenient incident schedule score falls in."""
    if score < 8.5:
        return "medium"
    if score < 55.2:
        return "elevated"
    return "low"


def summarize_incident_forecasts_for_schedule(items: list[IncidentForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_lenient_incident_schedules_from_forecast(items: list[IncidentForecast]) -> list[LenientIncidentSchedule]:
    out: list[LenientIncidentSchedule] = []
    for item in items:
        derived = new_lenient_incident_schedule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_lenient_incident_schedule(item: LenientIncidentSchedule) -> str:
    return classify_incident_digest(item.adjusted_load())
