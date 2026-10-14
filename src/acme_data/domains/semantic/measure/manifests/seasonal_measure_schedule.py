"""Seasonal measure schedules: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.digest.join_path_group import (
    JoinPathGroup,
    normalize_join_path_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalMeasureScheduleStatus(StrEnum):
    """Where a seasonal measure schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalMeasureSchedule:
    """One seasonal measure schedule, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    feature_name: str
    category: str
    revision: int
    batch_size: int
    window_days: int
    weight: float
    source: str
    drift: float
    status: SeasonalMeasureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureScheduleStatus) -> bool:
        match self.status:
            case SeasonalMeasureScheduleStatus.DRAFT:
                match next_:
                    case SeasonalMeasureScheduleStatus.PENDING | SeasonalMeasureScheduleStatus.SUSPENDED:
                        return True
                return False
            case SeasonalMeasureScheduleStatus.PENDING:
                return next_ == SeasonalMeasureScheduleStatus.ACTIVE or next_ == SeasonalMeasureScheduleStatus.CLOSED
            case SeasonalMeasureScheduleStatus.ACTIVE:
                match next_:
                    case SeasonalMeasureScheduleStatus.CLOSED:
                        return True
                return False
            case SeasonalMeasureScheduleStatus.SUSPENDED:
                return next_ == SeasonalMeasureScheduleStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalMeasureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'seasonal measure schedule'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.revision) - float(self.batch_size), 2)

    def copy(self) -> SeasonalMeasureSchedule:
        return SeasonalMeasureSchedule(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            feature_name=self.feature_name,
            category=self.category,
            revision=self.revision,
            batch_size=self.batch_size,
            window_days=self.window_days,
            weight=self.weight,
            source=self.source,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_measure_schedule(code: str, label: str) -> SeasonalMeasureSchedule:
    """Starts a seasonal measure schedule in status draft."""
    return SeasonalMeasureSchedule(
        code=code,
        label=label,
        maximum=0.0,
        feature_name="",
        category="",
        revision=0,
        batch_size=0,
        window_days=0,
        weight=0.0,
        source="",
        drift=0.0,
        status=SeasonalMeasureScheduleStatus.DRAFT,
    )


class SeasonalMeasureScheduleRule(Protocol):
    """A rule a seasonal measure schedule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureSchedule) -> list[str]: ...


@dataclass
class SeasonalMeasureScheduleCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMeasureSchedule) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMeasureScheduleCategoryLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureSchedule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureScheduleValidator:
    """Runs every rule of a seasonal measure schedule."""

    rules: list[SeasonalMeasureScheduleRule]

    def validate(self, item: SeasonalMeasureSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMeasureSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_schedule_validator() -> SeasonalMeasureScheduleValidator:
    return SeasonalMeasureScheduleValidator(
        rules=[SeasonalMeasureScheduleCodeLengthRule(max_length=86400), SeasonalMeasureScheduleWindowDaysRangeRule(min=120, max=3600), SeasonalMeasureScheduleCategoryLengthRule(max_length=120)],
    )


class SeasonalMeasureScheduleStore(Protocol):
    """Keeps seasonal measure schedules by code."""

    def find(self, code: str) -> SeasonalMeasureSchedule | None: ...

    def save(self, item: SeasonalMeasureSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureSchedule]: ...


@dataclass
class MemorySeasonalMeasureScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureSchedule]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureSchedule) -> None:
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

    def list(self) -> list[SeasonalMeasureSchedule]:
        out: list[SeasonalMeasureSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_schedule_store() -> SeasonalMeasureScheduleStore:
    return MemorySeasonalMeasureScheduleStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureScheduleStore
    entries: dict[str, SeasonalMeasureSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureSchedule]:
        return self.inner.list()


def new_cached_seasonal_measure_schedule_store(
    inner: MemorySeasonalMeasureScheduleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureScheduleStore:
    return CachedSeasonalMeasureScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureScheduleQuery:
    """Selects seasonal measure schedules. Empty fields match all."""

    category: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureSchedule]) -> list[SeasonalMeasureSchedule]:
        matched: list[SeasonalMeasureSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_schedules(
    store: SeasonalMeasureScheduleStore,
    query: SeasonalMeasureScheduleQuery,
) -> list[SeasonalMeasureSchedule]:
    return query.apply(store.list())


@dataclass
class SeasonalMeasureScheduleReport:
    """Totals of seasonal measure schedules by category."""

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


def build_seasonal_measure_schedule_report(
    title: str,
    items: list[SeasonalMeasureSchedule],
    clock: Clock,
) -> SeasonalMeasureScheduleReport:
    groups: dict[str, list[SeasonalMeasureSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMeasureSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return SeasonalMeasureScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalMeasureScheduleWorkflow:
    """Moves seasonal measure schedules through their life cycle and keeps a journal of what it did."""

    store: SeasonalMeasureScheduleStore
    validator: SeasonalMeasureScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMeasureScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMeasureScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_seasonal_measure_schedule_workflow(
    store: SeasonalMeasureScheduleStore,
    clock: Clock,
) -> SeasonalMeasureScheduleWorkflow:
    return SeasonalMeasureScheduleWorkflow(
        store=store,
        validator=default_seasonal_measure_schedule_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_measure_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_measure_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_join_path_groups_for_schedule(items: list[JoinPathGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_measure_schedules_from_group(items: list[JoinPathGroup]) -> list[SeasonalMeasureSchedule]:
    out: list[SeasonalMeasureSchedule] = []
    for item in items:
        derived = new_seasonal_measure_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_seasonal_measure_schedule(item: SeasonalMeasureSchedule) -> str:
    return normalize_join_path_group_code(item.code)
