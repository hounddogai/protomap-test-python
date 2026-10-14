"""Pending mapping windows: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.metric.scheduled_mapping_exception import (
    classify_scheduled_mapping_exception,
)
from acme_data.domains.ingestion.mapping.metric.weighted_mapping_record import WeightedMappingRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingMappingWindowStatus(StrEnum):
    """Where a pending mapping window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingMappingWindow:
    """One pending mapping window, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    ratio: float
    margin: float
    sample_rate: float
    attempts: int
    created_at: int
    starts_at: int
    status: PendingMappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMappingWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingMappingWindowStatus) -> bool:
        match self.status:
            case PendingMappingWindowStatus.IDLE:
                return next_ == PendingMappingWindowStatus.DRAINING
            case PendingMappingWindowStatus.WARMING:
                match next_:
                    case PendingMappingWindowStatus.STOPPED:
                        return True
                return False
            case PendingMappingWindowStatus.READY:
                return next_ == PendingMappingWindowStatus.STOPPED
            case PendingMappingWindowStatus.DRAINING:
                return next_ == PendingMappingWindowStatus.STOPPED
        return False

    def move_to(self, next_: PendingMappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.created_at) * self.margin, 2)

    def copy(self) -> PendingMappingWindow:
        return PendingMappingWindow(
            code=self.code,
            label=self.label,
            tags=self.tags,
            ratio=self.ratio,
            margin=self.margin,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            created_at=self.created_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_mapping_window(code: str, label: str) -> PendingMappingWindow:
    """Starts a pending mapping window in status idle."""
    return PendingMappingWindow(
        code=code,
        label=label,
        tags=[],
        ratio=0.0,
        margin=0.0,
        sample_rate=0.0,
        attempts=0,
        created_at=0,
        starts_at=0,
        status=PendingMappingWindowStatus.IDLE,
    )


class PendingMappingWindowRule(Protocol):
    """A rule a pending mapping window must pass. Check returns its problems, or none."""

    def check(self, item: PendingMappingWindow) -> list[str]: ...


@dataclass
class PendingMappingWindowSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingMappingWindow) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PendingMappingWindowMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingMappingWindow) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class PendingMappingWindowLabelLengthRule:
    max_length: int

    def check(self, item: PendingMappingWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingWindowCodeLengthRule:
    max_length: int

    def check(self, item: PendingMappingWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMappingWindowRequiredLabelRule:
    message: str

    def check(self, item: PendingMappingWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMappingWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingMappingWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class PendingMappingWindowValidator:
    """Runs every rule of a pending mapping window."""

    rules: list[PendingMappingWindowRule]

    def validate(self, item: PendingMappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_mapping_window_validator() -> PendingMappingWindowValidator:
    return PendingMappingWindowValidator(
        rules=[PendingMappingWindowSampleRateRangeRule(min=4.0, max=1572.2), PendingMappingWindowMarginRangeRule(min=6.7, max=2483.5), PendingMappingWindowLabelLengthRule(max_length=255), PendingMappingWindowCodeLengthRule(max_length=32), PendingMappingWindowRequiredLabelRule(message="pending mapping window needs an entry"), PendingMappingWindowAllowedLabelRule(allowed=["scheduled", "global", "scheduled"])],
    )


class PendingMappingWindowStore(Protocol):
    """Keeps pending mapping windows by code."""

    def find(self, code: str) -> PendingMappingWindow | None: ...

    def save(self, item: PendingMappingWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMappingWindow]: ...


@dataclass
class MemoryPendingMappingWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMappingWindow]
    order: list[str]

    def find(self, code: str) -> PendingMappingWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMappingWindow) -> None:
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

    def list(self) -> list[PendingMappingWindow]:
        out: list[PendingMappingWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_mapping_window_store() -> PendingMappingWindowStore:
    return MemoryPendingMappingWindowStore(items={}, order=[])


@dataclass
class CachedPendingMappingWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMappingWindowStore
    entries: dict[str, PendingMappingWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMappingWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMappingWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMappingWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMappingWindow]:
        return self.inner.list()


def new_cached_pending_mapping_window_store(
    inner: MemoryPendingMappingWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingMappingWindowStore:
    return CachedPendingMappingWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMappingWindowQuery:
    """Selects pending mapping windows. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMappingWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMappingWindow]) -> list[PendingMappingWindow]:
        matched: list[PendingMappingWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_mapping_windows(
    store: PendingMappingWindowStore,
    query: PendingMappingWindowQuery,
) -> list[PendingMappingWindow]:
    return query.apply(store.list())


class PendingMappingWindowStep(Protocol):
    """One step of the pending mapping window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMappingWindow, value: float) -> float: ...


@dataclass
class PendingMappingWindowCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PendingMappingWindow, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentPendingMappingWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingMappingWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingMappingWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMappingWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingMappingWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingMappingWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingMappingWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingMappingWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingMappingWindowEngine:
    """Runs the pending mapping window steps in order and keeps a trace of each."""

    steps: list[PendingMappingWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingMappingWindow) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingMappingWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_mapping_window_engine(flags: Registry) -> PendingMappingWindowEngine:
    return PendingMappingWindowEngine(
        steps=[PendingMappingWindowCreatedAtOffsetAdjuster(weight=0.87), PercentPendingMappingWindowAdjuster(percent=10.3), MinimumPendingMappingWindowAdjuster(minimum=19.1), FlaggedPendingMappingWindowAdjuster(flags=flags, flag="pending-mapping-window-regional", percent=-5.1), TieredPendingMappingWindowAdjuster(bounds=[1173.0, 3228.0, 4312.0], rates=[1.09, 1.16, 0.8])],
        trace=[],
        floor=3.9,
        ceiling=30015.8,
    )


@dataclass
class PendingMappingWindowReport:
    """Totals of pending mapping windows by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_mapping_window_report(
    title: str,
    items: list[PendingMappingWindow],
    clock: Clock,
) -> PendingMappingWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingMappingWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_mapping_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def pending_mapping_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_mapping_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_mapping_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_weighted_mapping_records_for_window(items: list[WeightedMappingRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_pending_mapping_windows_from_record(items: list[WeightedMappingRecord]) -> list[PendingMappingWindow]:
    out: list[PendingMappingWindow] = []
    for item in items:
        derived = new_pending_mapping_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_pending_mapping_window(item: PendingMappingWindow) -> str:
    return classify_scheduled_mapping_exception(item.net_value())
