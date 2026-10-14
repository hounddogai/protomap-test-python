"""Regional exposure windows: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalExposureWindowStatus(StrEnum):
    """Where a regional exposure window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalExposureWindow:
    """The record of a regional exposure window and its current status."""

    code: str
    label: str
    priority: int
    pinned: bool
    grace_days: int
    partition: str
    reviewer: str
    sample_rate: float
    source: str
    window_days: int
    attempts: int
    status: RegionalExposureWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExposureWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalExposureWindowStatus) -> bool:
        match self.status:
            case RegionalExposureWindowStatus.PLANNED:
                return next_ == RegionalExposureWindowStatus.COMPLETED
            case RegionalExposureWindowStatus.SCHEDULED:
                match next_:
                    case RegionalExposureWindowStatus.IN_PROGRESS:
                        return True
                return False
            case RegionalExposureWindowStatus.IN_PROGRESS:
                return next_ == RegionalExposureWindowStatus.CANCELLED
            case RegionalExposureWindowStatus.COMPLETED:
                match next_:
                    case RegionalExposureWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExposureWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional exposure window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional exposure window'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) - self.sample_rate, 2)

    def copy(self) -> RegionalExposureWindow:
        return RegionalExposureWindow(
            code=self.code,
            label=self.label,
            priority=self.priority,
            pinned=self.pinned,
            grace_days=self.grace_days,
            partition=self.partition,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            source=self.source,
            window_days=self.window_days,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_exposure_window(code: str, label: str) -> RegionalExposureWindow:
    """Starts a regional exposure window in status planned."""
    return RegionalExposureWindow(
        code=code,
        label=label,
        priority=0,
        pinned=False,
        grace_days=0,
        partition="",
        reviewer="",
        sample_rate=0.0,
        source="",
        window_days=0,
        attempts=0,
        status=RegionalExposureWindowStatus.PLANNED,
    )


class RegionalExposureWindowRule(Protocol):
    """A rule a regional exposure window must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExposureWindow) -> list[str]: ...


@dataclass
class RegionalExposureWindowPartitionLengthRule:
    max_length: int

    def check(self, item: RegionalExposureWindow) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExposureWindowGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExposureWindow) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExposureWindowWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExposureWindow) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExposureWindowValidator:
    """Runs every rule of a regional exposure window."""

    rules: list[RegionalExposureWindowRule]

    def validate(self, item: RegionalExposureWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExposureWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExposureWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_exposure_window_validator() -> RegionalExposureWindowValidator:
    return RegionalExposureWindowValidator(
        rules=[RegionalExposureWindowPartitionLengthRule(max_length=80), RegionalExposureWindowGraceDaysRangeRule(min=120, max=120), RegionalExposureWindowWindowDaysRangeRule(min=255, max=1000)],
    )


class RegionalExposureWindowStore(Protocol):
    """Keeps regional exposure windows by code."""

    def find(self, code: str) -> RegionalExposureWindow | None: ...

    def save(self, item: RegionalExposureWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExposureWindow]: ...


@dataclass
class MemoryRegionalExposureWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExposureWindow]
    order: list[str]

    def find(self, code: str) -> RegionalExposureWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExposureWindow) -> None:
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

    def list(self) -> list[RegionalExposureWindow]:
        out: list[RegionalExposureWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_exposure_window_store() -> RegionalExposureWindowStore:
    return MemoryRegionalExposureWindowStore(items={}, order=[])


@dataclass
class CachedRegionalExposureWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExposureWindowStore
    entries: dict[str, RegionalExposureWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExposureWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExposureWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExposureWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExposureWindow]:
        return self.inner.list()


def new_cached_regional_exposure_window_store(
    inner: MemoryRegionalExposureWindowStore,
    ttl: int,
    clock: Clock,
) -> RegionalExposureWindowStore:
    return CachedRegionalExposureWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExposureWindowQuery:
    """Selects regional exposure windows. Empty fields match all."""

    source: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExposureWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExposureWindow]) -> list[RegionalExposureWindow]:
        matched: list[RegionalExposureWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_exposure_windows(
    store: RegionalExposureWindowStore,
    query: RegionalExposureWindowQuery,
) -> list[RegionalExposureWindow]:
    return query.apply(store.list())


@dataclass
class RegionalExposureWindowReport:
    """Totals of regional exposure windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_regional_exposure_window_report(
    title: str,
    items: list[RegionalExposureWindow],
    clock: Clock,
) -> RegionalExposureWindowReport:
    groups: dict[str, list[RegionalExposureWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalExposureWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RegionalExposureWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_exposure_window_code(code: str) -> str:
    """Puts a regional exposure window code in its canonical REW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REW-"):
        return clean
    return f"REW-{clean.replace(' ', '-')}"


def regional_exposure_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60729.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60729.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_exposure_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_exposure_window(score: float) -> str:
    """Names the band a regional exposure window score falls in."""
    if score < 3.8:
        return "high"
    if score < 40.2:
        return "watch"
    if score < 59.5:
        return "critical"
    if score < 88.9:
        return "elevated"
    return "medium"
