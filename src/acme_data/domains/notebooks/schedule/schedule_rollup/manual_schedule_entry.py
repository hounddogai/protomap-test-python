"""Manual schedule entries: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualScheduleEntryStatus(StrEnum):
    """Where a manual schedule entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualScheduleEntry:
    """A manual schedule entry as the schedule team keeps it."""

    code: str
    name: str
    window_days: int
    accuracy: float
    summary: str
    created_at: int
    archived: bool
    segment: str
    partition: str
    status: ManualScheduleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleEntryStatus) -> bool:
        match self.status:
            case ManualScheduleEntryStatus.OPEN:
                match next_:
                    case ManualScheduleEntryStatus.RESOLVED:
                        return True
                return False
            case ManualScheduleEntryStatus.IN_REVIEW:
                match next_:
                    case ManualScheduleEntryStatus.RESOLVED | ManualScheduleEntryStatus.REOPENED:
                        return True
                return False
            case ManualScheduleEntryStatus.RESOLVED:
                match next_:
                    case ManualScheduleEntryStatus.ARCHIVED:
                        return True
                return False
            case ManualScheduleEntryStatus.REOPENED:
                match next_:
                    case ManualScheduleEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualScheduleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'manual schedule entry'} {self.code}"

    def net_total(self) -> float:
        return round(self.accuracy - float(self.created_at), 2)

    def copy(self) -> ManualScheduleEntry:
        return ManualScheduleEntry(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            accuracy=self.accuracy,
            summary=self.summary,
            created_at=self.created_at,
            archived=self.archived,
            segment=self.segment,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_schedule_entry(code: str, name: str) -> ManualScheduleEntry:
    """Starts a manual schedule entry in status open."""
    return ManualScheduleEntry(
        code=code,
        name=name,
        window_days=0,
        accuracy=0.0,
        summary="",
        created_at=0,
        archived=False,
        segment="",
        partition="",
        status=ManualScheduleEntryStatus.OPEN,
    )


class ManualScheduleEntryRule(Protocol):
    """A rule a manual schedule entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleEntry) -> list[str]: ...


@dataclass
class ManualScheduleEntrySummaryLengthRule:
    max_length: int

    def check(self, item: ManualScheduleEntry) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleEntryArchivedGuardRule:
    limit: int

    def check(self, item: ManualScheduleEntry) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class ManualScheduleEntryNameLengthRule:
    max_length: int

    def check(self, item: ManualScheduleEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleEntrySegmentLengthRule:
    max_length: int

    def check(self, item: ManualScheduleEntry) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleEntryValidator:
    """Runs every rule of a manual schedule entry."""

    rules: list[ManualScheduleEntryRule]

    def validate(self, item: ManualScheduleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualScheduleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_entry_validator() -> ManualScheduleEntryValidator:
    return ManualScheduleEntryValidator(
        rules=[ManualScheduleEntrySummaryLengthRule(max_length=80), ManualScheduleEntryArchivedGuardRule(limit=32), ManualScheduleEntryNameLengthRule(max_length=86400), ManualScheduleEntrySegmentLengthRule(max_length=80)],
    )


class ManualScheduleEntryStore(Protocol):
    """Keeps manual schedule entries by code."""

    def find(self, code: str) -> ManualScheduleEntry | None: ...

    def save(self, item: ManualScheduleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleEntry]: ...


@dataclass
class MemoryManualScheduleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleEntry]
    order: list[str]

    def find(self, code: str) -> ManualScheduleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleEntry) -> None:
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

    def list(self) -> list[ManualScheduleEntry]:
        out: list[ManualScheduleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_entry_store() -> ManualScheduleEntryStore:
    return MemoryManualScheduleEntryStore(items={}, order=[])


@dataclass
class CachedManualScheduleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleEntryStore
    entries: dict[str, ManualScheduleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleEntry]:
        return self.inner.list()


def new_cached_manual_schedule_entry_store(
    inner: MemoryManualScheduleEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleEntryStore:
    return CachedManualScheduleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleEntryQuery:
    """Selects manual schedule entries. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleEntry]) -> list[ManualScheduleEntry]:
        matched: list[ManualScheduleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_entries(
    store: ManualScheduleEntryStore,
    query: ManualScheduleEntryQuery,
) -> list[ManualScheduleEntry]:
    return query.apply(store.list())


class ManualScheduleEntryModifier(Protocol):
    """One step of the manual schedule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualScheduleEntry, value: float) -> float: ...


@dataclass
class SegmentManualScheduleEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ManualScheduleEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapManualScheduleEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualScheduleEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualScheduleEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualScheduleEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualScheduleEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualScheduleEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualScheduleEntryEngine:
    """Runs the manual schedule entry steps in order and keeps a trace of each."""

    steps: list[ManualScheduleEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualScheduleEntry) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ManualScheduleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_schedule_entry_engine(flags: Registry) -> ManualScheduleEntryEngine:
    return ManualScheduleEntryEngine(
        steps=[SegmentManualScheduleEntryAdjuster(factors={"north": 0.84, "west": 1.2, "east": 0.92}), CapManualScheduleEntryAdjuster(cap=4632.0), FlaggedManualScheduleEntryAdjuster(flags=flags, flag="manual-schedule-entry-legacy", percent=-2.0), PercentManualScheduleEntryAdjuster(percent=11.1)],
        trace=[],
        floor=1.0,
        ceiling=85073.8,
    )


@dataclass
class ManualScheduleEntryView:
    """How screens and exports show a manual schedule entry."""

    code: str
    name_text: str
    window_days: str
    accuracy_text: str
    summary_text: str
    created_at_text: str
    archived: str
    segment_text: str
    partition_text: str
    status_label: str


def to_manual_schedule_entry_view(item: ManualScheduleEntry) -> ManualScheduleEntryView:
    return ManualScheduleEntryView(
        code=truncate(item.code, 40),
        name_text=truncate(item.name, 40),
        window_days=str(item.window_days),
        accuracy_text=format(item.accuracy, ".2f"),
        summary_text=item.summary,
        created_at_text=str(item.created_at),
        archived=f"{item.archived}",
        segment_text=item.segment,
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_manual_schedule_entry_views(items: list[ManualScheduleEntry]) -> list[ManualScheduleEntryView]:
    views: list[ManualScheduleEntryView] = []
    for item in items:
        views.append(to_manual_schedule_entry_view(item))
    return views


def sum_manual_schedule_entry_view(view: ManualScheduleEntryView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_accuracy = float(view.accuracy_text)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_window_days) + parsed_accuracy + float(parsed_created_at)


@dataclass
class ManualScheduleEntryReport:
    """Totals of manual schedule entries by segment."""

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


def build_manual_schedule_entry_report(
    title: str,
    items: list[ManualScheduleEntry],
    clock: Clock,
) -> ManualScheduleEntryReport:
    groups: dict[str, list[ManualScheduleEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualScheduleEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return ManualScheduleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_manual_schedule_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_schedule_entry(score: float) -> str:
    """Names the band a manual schedule entry score falls in."""
    if score < 58.6:
        return "critical"
    if score < 63.1:
        return "watch"
    if score < 91.4:
        return "elevated"
    return "medium"
