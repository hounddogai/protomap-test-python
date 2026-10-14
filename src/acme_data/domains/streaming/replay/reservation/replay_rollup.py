"""Replay rollups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayRollupStatus(StrEnum):
    """Where a replay rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ReplayRollup:
    """A replay rollup. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    weight: float
    unit: str
    freshness_hours: int
    duration_minutes: int
    created_at: int
    contact_email: str
    status: ReplayRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ReplayRollupStatus) -> bool:
        match self.status:
            case ReplayRollupStatus.OPEN:
                return next_ == ReplayRollupStatus.REOPENED
            case ReplayRollupStatus.IN_REVIEW:
                match next_:
                    case ReplayRollupStatus.RESOLVED:
                        return True
                return False
            case ReplayRollupStatus.RESOLVED:
                return next_ == ReplayRollupStatus.ARCHIVED
            case ReplayRollupStatus.REOPENED:
                return next_ == ReplayRollupStatus.ARCHIVED
        return False

    def move_to(self, next_: ReplayRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(self.weight - float(self.duration_minutes), 2)

    def copy(self) -> ReplayRollup:
        return ReplayRollup(
            code=self.code,
            label=self.label,
            country=self.country,
            weight=self.weight,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            created_at=self.created_at,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_replay_rollup(code: str, label: str) -> ReplayRollup:
    """Starts a replay rollup in status open."""
    return ReplayRollup(
        code=code,
        label=label,
        country="",
        weight=0.0,
        unit="",
        freshness_hours=0,
        duration_minutes=0,
        created_at=0,
        contact_email="",
        status=ReplayRollupStatus.OPEN,
    )


class ReplayRollupRule(Protocol):
    """A rule a replay rollup must pass. Check returns its problems, or none."""

    def check(self, item: ReplayRollup) -> list[str]: ...


@dataclass
class ReplayRollupRequiredCountryRule:
    message: str

    def check(self, item: ReplayRollup) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayRollupCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ReplayRollup) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ReplayRollupUnitLengthRule:
    max_length: int

    def check(self, item: ReplayRollup) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayRollupCountryLengthRule:
    max_length: int

    def check(self, item: ReplayRollup) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayRollupRequiredLabelRule:
    message: str

    def check(self, item: ReplayRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayRollupValidator:
    """Runs every rule of a replay rollup."""

    rules: list[ReplayRollupRule]

    def validate(self, item: ReplayRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_rollup_validator() -> ReplayRollupValidator:
    return ReplayRollupValidator(
        rules=[ReplayRollupRequiredCountryRule(message="replay rollup needs an entry"), ReplayRollupCreatedAtRangeRule(min=86400, max=86400), ReplayRollupUnitLengthRule(max_length=255), ReplayRollupCountryLengthRule(max_length=80), ReplayRollupRequiredLabelRule(message="replay rollup needs an entry")],
    )


class ReplayRollupStore(Protocol):
    """Keeps replay rollups by code."""

    def find(self, code: str) -> ReplayRollup | None: ...

    def save(self, item: ReplayRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayRollup]: ...


@dataclass
class MemoryReplayRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayRollup]
    order: list[str]

    def find(self, code: str) -> ReplayRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayRollup) -> None:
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

    def list(self) -> list[ReplayRollup]:
        out: list[ReplayRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_rollup_store() -> ReplayRollupStore:
    return MemoryReplayRollupStore(items={}, order=[])


@dataclass
class CachedReplayRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayRollupStore
    entries: dict[str, ReplayRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayRollup]:
        return self.inner.list()


def new_cached_replay_rollup_store(inner: MemoryReplayRollupStore, ttl: int, clock: Clock) -> ReplayRollupStore:
    return CachedReplayRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayRollupQuery:
    """Selects replay rollups. Empty fields match all."""

    country: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayRollup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayRollup]) -> list[ReplayRollup]:
        matched: list[ReplayRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_rollups(store: ReplayRollupStore, query: ReplayRollupQuery) -> list[ReplayRollup]:
    return query.apply(store.list())


@dataclass
class ReplayRollupView:
    """How screens and exports show a replay rollup."""

    code: str
    label: str
    country: str
    weight: str
    unit: str
    freshness_hours: str
    duration_minutes: str
    created_at: str
    contact_email: str
    status_label: str


def to_replay_rollup_view(item: ReplayRollup) -> ReplayRollupView:
    return ReplayRollupView(
        code=truncate(item.code, 40),
        label=item.label,
        country=item.country,
        weight=format(item.weight, ".2f"),
        unit=item.unit,
        freshness_hours=str(item.freshness_hours),
        duration_minutes=str(item.duration_minutes),
        created_at=str(item.created_at),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_replay_rollup_views(items: list[ReplayRollup]) -> list[ReplayRollupView]:
    views: list[ReplayRollupView] = []
    for item in items:
        views.append(to_replay_rollup_view(item))
    return views


def sum_replay_rollup_view(view: ReplayRollupView) -> float:
    parsed_weight = float(view.weight)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_weight + float(parsed_freshness_hours) + float(parsed_duration_minutes)


@dataclass
class ReplayRollupReport:
    """Totals of replay rollups by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_replay_rollup_report(title: str, items: list[ReplayRollup], clock: Clock) -> ReplayRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ReplayRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayRollupService:
    """Moves replay rollups through their life cycle and keeps a journal of what it did."""

    store: ReplayRollupStore
    validator: ReplayRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayRollupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayRollupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_replay_rollup_service(store: ReplayRollupStore, clock: Clock) -> ReplayRollupService:
    return ReplayRollupService(store=store, validator=default_replay_rollup_validator(), clock=clock, journal=[])


def replay_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def replay_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_replay_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def replay_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81076.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81076.0:
            break
        spent += amount
        accepted += 1
    return accepted
