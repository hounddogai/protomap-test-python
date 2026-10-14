"""Backfill windows: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillWindowStatus(StrEnum):
    """Where a backfill window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillWindow:
    """One backfill window, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    floor_value: float
    maximum: float
    checksum: str
    accuracy: float
    external_ref: str
    schema_version: int
    status: BackfillWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillWindowStatus) -> bool:
        match self.status:
            case BackfillWindowStatus.CREATED:
                match next_:
                    case BackfillWindowStatus.PUBLISHED | BackfillWindowStatus.RETIRED:
                        return True
                return False
            case BackfillWindowStatus.VALIDATED:
                return next_ == BackfillWindowStatus.PUBLISHED or next_ == BackfillWindowStatus.RETIRED
            case BackfillWindowStatus.PUBLISHED:
                return next_ == BackfillWindowStatus.RETIRED
        return False

    def move_to(self, next_: BackfillWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(self.margin * self.maximum, 2)

    def copy(self) -> BackfillWindow:
        return BackfillWindow(
            code=self.code,
            name=self.name,
            margin=self.margin,
            floor_value=self.floor_value,
            maximum=self.maximum,
            checksum=self.checksum,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_window(code: str, name: str) -> BackfillWindow:
    """Starts a backfill window in status created."""
    return BackfillWindow(
        code=code,
        name=name,
        margin=0.0,
        floor_value=0.0,
        maximum=0.0,
        checksum="",
        accuracy=0.0,
        external_ref="",
        schema_version=0,
        status=BackfillWindowStatus.CREATED,
    )


class BackfillWindowStore(Protocol):
    """Keeps backfill windows by code."""

    def find(self, code: str) -> BackfillWindow | None: ...

    def save(self, item: BackfillWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillWindow]: ...


@dataclass
class MemoryBackfillWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillWindow]
    order: list[str]

    def find(self, code: str) -> BackfillWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillWindow) -> None:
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

    def list(self) -> list[BackfillWindow]:
        out: list[BackfillWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_window_store() -> BackfillWindowStore:
    return MemoryBackfillWindowStore(items={}, order=[])


@dataclass
class CachedBackfillWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillWindowStore
    entries: dict[str, BackfillWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillWindow]:
        return self.inner.list()


def new_cached_backfill_window_store(
    inner: MemoryBackfillWindowStore,
    ttl: int,
    clock: Clock,
) -> BackfillWindowStore:
    return CachedBackfillWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillWindowQuery:
    """Selects backfill windows. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillWindow]) -> list[BackfillWindow]:
        matched: list[BackfillWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_windows(store: BackfillWindowStore, query: BackfillWindowQuery) -> list[BackfillWindow]:
    return query.apply(store.list())


class BackfillWindowModifier(Protocol):
    """One step of the backfill window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillWindow, value: float) -> float: ...


@dataclass
class RoundingBackfillWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBackfillWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BackfillWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBackfillWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillWindowFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BackfillWindow, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class BackfillWindowEngine:
    """Runs the backfill window steps in order and keeps a trace of each."""

    steps: list[BackfillWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillWindow) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BackfillWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_window_engine() -> BackfillWindowEngine:
    return BackfillWindowEngine(
        steps=[RoundingBackfillWindowAdjuster(step=5.0), PercentBackfillWindowAdjuster(percent=-13.4), NameBackfillWindowAdjuster(factors={"central": 1.33}), CapBackfillWindowAdjuster(cap=22909.0), BackfillWindowFloorValueOffsetAdjuster(weight=1.01)],
        trace=[],
        floor=4.3,
        ceiling=16402.8,
    )


@dataclass
class BackfillWindowReport:
    """Totals of backfill windows by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_backfill_window_report(title: str, items: list[BackfillWindow], clock: Clock) -> BackfillWindowReport:
    groups: dict[str, list[BackfillWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return BackfillWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_backfill_window_code(code: str) -> str:
    """Puts a backfill window code in its canonical BW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BW-"):
        return clean
    return f"BW-{clean.replace(' ', '-')}"


def backfill_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def backfill_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
