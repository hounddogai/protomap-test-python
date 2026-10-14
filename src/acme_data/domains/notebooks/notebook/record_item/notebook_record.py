"""Notebook records: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.preference.capped_schedule_preference import (
    CappedSchedulePreference,
    capped_schedule_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookRecordStatus(StrEnum):
    """Where a notebook record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookRecord:
    """A notebook record as the notebook team keeps it."""

    code: str
    title: str
    expires_at: int
    attributes: dict[str, str]
    duration_minutes: int
    capacity: int
    archived: bool
    updated_at: int
    drift: float
    status: NotebookRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookRecordStatus) -> bool:
        match self.status:
            case NotebookRecordStatus.OPEN:
                match next_:
                    case NotebookRecordStatus.IN_REVIEW | NotebookRecordStatus.REOPENED:
                        return True
                return False
            case NotebookRecordStatus.IN_REVIEW:
                return next_ == NotebookRecordStatus.ARCHIVED
            case NotebookRecordStatus.RESOLVED:
                return next_ == NotebookRecordStatus.REOPENED or next_ == NotebookRecordStatus.ARCHIVED
            case NotebookRecordStatus.REOPENED:
                return next_ == NotebookRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: NotebookRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.expires_at) + float(self.capacity), 2)

    def copy(self) -> NotebookRecord:
        return NotebookRecord(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            attributes=self.attributes,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            archived=self.archived,
            updated_at=self.updated_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_record(code: str, title: str) -> NotebookRecord:
    """Starts a notebook record in status open."""
    return NotebookRecord(
        code=code,
        title=title,
        expires_at=0,
        attributes={},
        duration_minutes=0,
        capacity=0,
        archived=False,
        updated_at=0,
        drift=0.0,
        status=NotebookRecordStatus.OPEN,
    )


class NotebookRecordRule(Protocol):
    """A rule a notebook record must pass. Check returns its problems, or none."""

    def check(self, item: NotebookRecord) -> list[str]: ...


@dataclass
class NotebookRecordTitleLengthRule:
    max_length: int

    def check(self, item: NotebookRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookRecordCodePrefixRule:
    prefix: str

    def check(self, item: NotebookRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: NotebookRecord) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class NotebookRecordCapacityRangeRule:
    min: int
    max: int

    def check(self, item: NotebookRecord) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class NotebookRecordCodeLengthRule:
    max_length: int

    def check(self, item: NotebookRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookRecordValidator:
    """Runs every rule of a notebook record."""

    rules: list[NotebookRecordRule]

    def validate(self, item: NotebookRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_record_validator() -> NotebookRecordValidator:
    return NotebookRecordValidator(
        rules=[NotebookRecordTitleLengthRule(max_length=255), NotebookRecordCodePrefixRule(prefix="OPS"), NotebookRecordDurationMinutesRangeRule(min=32, max=120), NotebookRecordCapacityRangeRule(min=80, max=3600), NotebookRecordCodeLengthRule(max_length=16)],
    )


class NotebookRecordStore(Protocol):
    """Keeps notebook records by code."""

    def find(self, code: str) -> NotebookRecord | None: ...

    def save(self, item: NotebookRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookRecord]: ...


@dataclass
class MemoryNotebookRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookRecord]
    order: list[str]

    def find(self, code: str) -> NotebookRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookRecord) -> None:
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

    def list(self) -> list[NotebookRecord]:
        out: list[NotebookRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_record_store() -> NotebookRecordStore:
    return MemoryNotebookRecordStore(items={}, order=[])


@dataclass
class CachedNotebookRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookRecordStore
    entries: dict[str, NotebookRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookRecord]:
        return self.inner.list()


def new_cached_notebook_record_store(
    inner: MemoryNotebookRecordStore,
    ttl: int,
    clock: Clock,
) -> NotebookRecordStore:
    return CachedNotebookRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookRecordQuery:
    """Selects notebook records. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookRecord) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookRecord]) -> list[NotebookRecord]:
        matched: list[NotebookRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_records(store: NotebookRecordStore, query: NotebookRecordQuery) -> list[NotebookRecord]:
    return query.apply(store.list())


class NotebookRecordFactor(Protocol):
    """One step of the notebook record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookRecord, value: float) -> float: ...


@dataclass
class NotebookRecordUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TitleNotebookRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredNotebookRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapNotebookRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentNotebookRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookRecordEngine:
    """Runs the notebook record steps in order and keeps a trace of each."""

    steps: list[NotebookRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookRecord) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_record_engine() -> NotebookRecordEngine:
    return NotebookRecordEngine(
        steps=[NotebookRecordUpdatedAtOffsetAdjuster(weight=2.0), TitleNotebookRecordAdjuster(factors={"retail": 0.71, "east": 0.86}), TieredNotebookRecordAdjuster(bounds=[5125.0, 6703.0], rates=[0.95, 0.83]), CapNotebookRecordAdjuster(cap=31981.0), PercentNotebookRecordAdjuster(percent=7.1), RoundingNotebookRecordAdjuster(step=0.5)],
        trace=[],
        floor=0.2,
        ceiling=75279.6,
    )


@dataclass
class NotebookRecordView:
    """How screens and exports show a notebook record."""

    code_text: str
    title: str
    expires_at_text: str
    duration_minutes: str
    capacity: str
    archived: str
    updated_at_text: str
    drift_text: str
    status_label: str


def to_notebook_record_view(item: NotebookRecord) -> NotebookRecordView:
    return NotebookRecordView(
        code_text=item.code,
        title=item.title,
        expires_at_text=str(item.expires_at),
        duration_minutes=str(item.duration_minutes),
        capacity=str(item.capacity),
        archived=f"{item.archived}",
        updated_at_text=str(item.updated_at),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_record_views(items: list[NotebookRecord]) -> list[NotebookRecordView]:
    views: list[NotebookRecordView] = []
    for item in items:
        views.append(to_notebook_record_view(item))
    return views


def sum_notebook_record_view(view: NotebookRecordView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_capacity = int(view.capacity)
    return float(parsed_expires_at) + float(parsed_duration_minutes) + float(parsed_capacity)


@dataclass
class NotebookRecordReport:
    """Totals of notebook records by title."""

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


def build_notebook_record_report(title: str, items: list[NotebookRecord], clock: Clock) -> NotebookRecordReport:
    groups: dict[str, list[NotebookRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return NotebookRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def notebook_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_notebook_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_schedule_preferences_for_record(items: list[CappedSchedulePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_notebook_records_from_preference(items: list[CappedSchedulePreference]) -> list[NotebookRecord]:
    out: list[NotebookRecord] = []
    for item in items:
        derived = new_notebook_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_notebook_record(item: NotebookRecord) -> str:
    return capped_schedule_preference_bucket(item.projected_total())
