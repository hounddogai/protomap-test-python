"""Sync run schedules: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.variance.capped_cursor_variance import CappedCursorVariance
from acme_data.domains.ingestion.cursor.variance.cursor_estimate import cursor_estimate_weight
from acme_data.domains.ingestion.throttle.snapshot.throttle_snapshot import classify_throttle_snapshot
from acme_data.domains.ingestion.throttle.snapshot.throttle_variance import ThrottleVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunScheduleStatus(StrEnum):
    """Where a sync run schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SyncRunSchedule:
    """The record of a sync run schedule and its current status."""

    code: str
    label: str
    version: int
    priority: int
    grace_days: int
    visible: bool
    revision: int
    segment: str
    external_ref: str
    drift: float
    cost: float
    status: SyncRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SyncRunScheduleStatus) -> bool:
        match self.status:
            case SyncRunScheduleStatus.NEW:
                match next_:
                    case SyncRunScheduleStatus.RUNNING | SyncRunScheduleStatus.FAILED:
                        return True
                return False
            case SyncRunScheduleStatus.QUEUED:
                return next_ == SyncRunScheduleStatus.DONE
            case SyncRunScheduleStatus.RUNNING:
                match next_:
                    case SyncRunScheduleStatus.DONE:
                        return True
                return False
            case SyncRunScheduleStatus.DONE:
                match next_:
                    case SyncRunScheduleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(float(self.grace_days) * float(self.version), 2)

    def copy(self) -> SyncRunSchedule:
        return SyncRunSchedule(
            code=self.code,
            label=self.label,
            version=self.version,
            priority=self.priority,
            grace_days=self.grace_days,
            visible=self.visible,
            revision=self.revision,
            segment=self.segment,
            external_ref=self.external_ref,
            drift=self.drift,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_schedule(code: str, label: str) -> SyncRunSchedule:
    """Starts a sync run schedule in status new."""
    return SyncRunSchedule(
        code=code,
        label=label,
        version=0,
        priority=0,
        grace_days=0,
        visible=False,
        revision=0,
        segment="",
        external_ref="",
        drift=0.0,
        cost=0.0,
        status=SyncRunScheduleStatus.NEW,
    )


class SyncRunScheduleRule(Protocol):
    """A rule a sync run schedule must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunSchedule) -> list[str]: ...


@dataclass
class SyncRunScheduleCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunScheduleSegmentLengthRule:
    max_length: int

    def check(self, item: SyncRunSchedule) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunScheduleVisibleGuardRule:
    limit: int

    def check(self, item: SyncRunSchedule) -> list[str]:
        if item.visible and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while visible"]
        return []


@dataclass
class SyncRunSchedulePriorityRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunSchedule) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class SyncRunScheduleValidator:
    """Runs every rule of a sync run schedule."""

    rules: list[SyncRunScheduleRule]

    def validate(self, item: SyncRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_schedule_validator() -> SyncRunScheduleValidator:
    return SyncRunScheduleValidator(
        rules=[SyncRunScheduleCodePrefixRule(prefix="X"), SyncRunScheduleSegmentLengthRule(max_length=32), SyncRunScheduleVisibleGuardRule(limit=32), SyncRunSchedulePriorityRangeRule(min=32, max=80)],
    )


class SyncRunScheduleStore(Protocol):
    """Keeps sync run schedules by code."""

    def find(self, code: str) -> SyncRunSchedule | None: ...

    def save(self, item: SyncRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunSchedule]: ...


@dataclass
class MemorySyncRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunSchedule]
    order: list[str]

    def find(self, code: str) -> SyncRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunSchedule) -> None:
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

    def list(self) -> list[SyncRunSchedule]:
        out: list[SyncRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_schedule_store() -> SyncRunScheduleStore:
    return MemorySyncRunScheduleStore(items={}, order=[])


@dataclass
class CachedSyncRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunScheduleStore
    entries: dict[str, SyncRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunSchedule]:
        return self.inner.list()


def new_cached_sync_run_schedule_store(
    inner: MemorySyncRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> SyncRunScheduleStore:
    return CachedSyncRunScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunScheduleQuery:
    """Selects sync run schedules. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunSchedule]) -> list[SyncRunSchedule]:
        matched: list[SyncRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_schedules(store: SyncRunScheduleStore, query: SyncRunScheduleQuery) -> list[SyncRunSchedule]:
    return query.apply(store.list())


class SyncRunScheduleModifier(Protocol):
    """One step of the sync run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunSchedule, value: float) -> float: ...


@dataclass
class PercentSyncRunScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSyncRunScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSyncRunScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SyncRunScheduleCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: SyncRunSchedule, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class SyncRunScheduleEngine:
    """Runs the sync run schedule steps in order and keeps a trace of each."""

    steps: list[SyncRunScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunSchedule) -> float:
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

    def evaluate_all(self, items: list[SyncRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_schedule_engine() -> SyncRunScheduleEngine:
    return SyncRunScheduleEngine(
        steps=[PercentSyncRunScheduleAdjuster(percent=16.0), CapSyncRunScheduleAdjuster(cap=15284.0), RoundingSyncRunScheduleAdjuster(step=0.25), TieredSyncRunScheduleAdjuster(bounds=[1088.0, 1720.0, 4899.0, 6271.0], rates=[0.98, 0.88, 0.84, 0.82]), SyncRunScheduleCostOffsetAdjuster(weight=0.72)],
        trace=[],
        floor=4.6,
        ceiling=30856.9,
    )


@dataclass
class SyncRunScheduleReport:
    """Totals of sync run schedules by segment."""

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


def build_sync_run_schedule_report(title: str, items: list[SyncRunSchedule], clock: Clock) -> SyncRunScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def sync_run_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_sync_run_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_sync_run_schedule_code(code: str) -> str:
    """Puts a sync run schedule code in its canonical SRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRS-"):
        return clean
    return f"SRS-{clean.replace(' ', '-')}"


def summarize_capped_cursor_variances_for_schedule(items: list[CappedCursorVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_sync_run_schedules_from_variance(items: list[CappedCursorVariance]) -> list[SyncRunSchedule]:
    out: list[SyncRunSchedule] = []
    for item in items:
        derived = new_sync_run_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_sync_run_schedule(item: SyncRunSchedule) -> float:
    return cursor_estimate_weight(9, True)


def summarize_throttle_variances_for_schedule(items: list[ThrottleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_sync_run_schedules_from_variance_extra(items: list[ThrottleVariance]) -> list[SyncRunSchedule]:
    out: list[SyncRunSchedule] = []
    for item in items:
        derived = new_sync_run_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_sync_run_schedule(item: SyncRunSchedule) -> str:
    return classify_throttle_snapshot(item.projected_total())
