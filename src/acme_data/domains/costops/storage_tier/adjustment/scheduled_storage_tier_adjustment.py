"""Scheduled storage tier adjustments: the record, its validation rules, stores, calculation, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStorageTierAdjustmentStatus(StrEnum):
    """Where a scheduled storage tier adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledStorageTierAdjustment:
    """A scheduled storage tier adjustment as the storage tier team keeps it."""

    code: str
    title: str
    dataset_id: str
    starts_at: int
    duration_minutes: int
    pinned: bool
    status: ScheduledStorageTierAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierAdjustmentStatus) -> bool:
        match self.status:
            case ScheduledStorageTierAdjustmentStatus.REQUESTED:
                return next_ == ScheduledStorageTierAdjustmentStatus.REVOKED
            case ScheduledStorageTierAdjustmentStatus.GRANTED:
                return next_ == ScheduledStorageTierAdjustmentStatus.REVOKED or next_ == ScheduledStorageTierAdjustmentStatus.EXPIRED
            case ScheduledStorageTierAdjustmentStatus.REVOKED:
                match next_:
                    case ScheduledStorageTierAdjustmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStorageTierAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.starts_at) + float(self.duration_minutes), 2)

    def copy(self) -> ScheduledStorageTierAdjustment:
        return ScheduledStorageTierAdjustment(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_storage_tier_adjustment(code: str, title: str) -> ScheduledStorageTierAdjustment:
    """Starts a scheduled storage tier adjustment in status requested."""
    return ScheduledStorageTierAdjustment(
        code=code,
        title=title,
        dataset_id="",
        starts_at=0,
        duration_minutes=0,
        pinned=False,
        status=ScheduledStorageTierAdjustmentStatus.REQUESTED,
    )


class ScheduledStorageTierAdjustmentRule(Protocol):
    """A rule a scheduled storage tier adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStorageTierAdjustment) -> list[str]: ...


@dataclass
class ScheduledStorageTierAdjustmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierAdjustment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledStorageTierAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledStorageTierAdjustmentRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduledStorageTierAdjustment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierAdjustmentValidator:
    """Runs every rule of a scheduled storage tier adjustment."""

    rules: list[ScheduledStorageTierAdjustmentRule]

    def validate(self, item: ScheduledStorageTierAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledStorageTierAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStorageTierAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_storage_tier_adjustment_validator() -> ScheduledStorageTierAdjustmentValidator:
    return ScheduledStorageTierAdjustmentValidator(
        rules=[ScheduledStorageTierAdjustmentDatasetIdLengthRule(max_length=32), ScheduledStorageTierAdjustmentCodePrefixRule(prefix="OPS"), ScheduledStorageTierAdjustmentRequiredDatasetIdRule(message="scheduled storage tier adjustment needs this field")],
    )


class ScheduledStorageTierAdjustmentStore(Protocol):
    """Keeps scheduled storage tier adjustments by code."""

    def find(self, code: str) -> ScheduledStorageTierAdjustment | None: ...

    def save(self, item: ScheduledStorageTierAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStorageTierAdjustment]: ...


@dataclass
class MemoryScheduledStorageTierAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStorageTierAdjustment]
    order: list[str]

    def find(self, code: str) -> ScheduledStorageTierAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStorageTierAdjustment) -> None:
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

    def list(self) -> list[ScheduledStorageTierAdjustment]:
        out: list[ScheduledStorageTierAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_storage_tier_adjustment_store() -> ScheduledStorageTierAdjustmentStore:
    return MemoryScheduledStorageTierAdjustmentStore(items={}, order=[])


@dataclass
class CachedScheduledStorageTierAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStorageTierAdjustmentStore
    entries: dict[str, ScheduledStorageTierAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStorageTierAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStorageTierAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStorageTierAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStorageTierAdjustment]:
        return self.inner.list()


def new_cached_scheduled_storage_tier_adjustment_store(
    inner: MemoryScheduledStorageTierAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStorageTierAdjustmentStore:
    return CachedScheduledStorageTierAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStorageTierAdjustmentQuery:
    """Selects scheduled storage tier adjustments. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStorageTierAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStorageTierAdjustment]) -> list[ScheduledStorageTierAdjustment]:
        matched: list[ScheduledStorageTierAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_storage_tier_adjustments(
    store: ScheduledStorageTierAdjustmentStore,
    query: ScheduledStorageTierAdjustmentQuery,
) -> list[ScheduledStorageTierAdjustment]:
    return query.apply(store.list())


class ScheduledStorageTierAdjustmentFactor(Protocol):
    """One step of the scheduled storage tier adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float: ...


@dataclass
class PercentScheduledStorageTierAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduledStorageTierAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledStorageTierAdjustmentDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapScheduledStorageTierAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledStorageTierAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledStorageTierAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledStorageTierAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledStorageTierAdjustmentEngine:
    """Runs the scheduled storage tier adjustment steps in order and keeps a trace of each."""

    steps: list[ScheduledStorageTierAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledStorageTierAdjustment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledStorageTierAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_storage_tier_adjustment_engine(flags: Registry) -> ScheduledStorageTierAdjustmentEngine:
    return ScheduledStorageTierAdjustmentEngine(
        steps=[PercentScheduledStorageTierAdjustmentAdjuster(percent=-20.3), TitleScheduledStorageTierAdjustmentAdjuster(factors={"north": 1.15, "online": 1.29, "retail": 1.13}), ScheduledStorageTierAdjustmentDurationMinutesOffsetAdjuster(weight=1.42), CapScheduledStorageTierAdjustmentAdjuster(cap=19168.0), MinimumScheduledStorageTierAdjustmentAdjuster(minimum=0.5), FlaggedScheduledStorageTierAdjustmentAdjuster(flags=flags, flag="scheduled-storage-tier-adjustment-default", percent=5.9)],
        trace=[],
        floor=2.4,
        ceiling=62531.6,
    )


@dataclass
class ScheduledStorageTierAdjustmentReport:
    """Totals of scheduled storage tier adjustments by title."""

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


def build_scheduled_storage_tier_adjustment_report(
    title: str,
    items: list[ScheduledStorageTierAdjustment],
    clock: Clock,
) -> ScheduledStorageTierAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledStorageTierAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_storage_tier_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_storage_tier_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def scheduled_storage_tier_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
