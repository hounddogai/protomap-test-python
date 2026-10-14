"""Scheduled feature view snapshots: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_template.rolling_shadow_template import (
    RollingShadowTemplate,
    normalize_rolling_shadow_template_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledFeatureViewSnapshotStatus(StrEnum):
    """Where a scheduled feature view snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledFeatureViewSnapshot:
    """The record of a scheduled feature view snapshot and its current status."""

    code: str
    name: str
    description: str
    expires_at: int
    row_count: int
    capacity: int
    ends_at: int
    status: ScheduledFeatureViewSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledFeatureViewSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledFeatureViewSnapshotStatus) -> bool:
        match self.status:
            case ScheduledFeatureViewSnapshotStatus.CREATED:
                match next_:
                    case ScheduledFeatureViewSnapshotStatus.RETIRED:
                        return True
                return False
            case ScheduledFeatureViewSnapshotStatus.VALIDATED:
                match next_:
                    case ScheduledFeatureViewSnapshotStatus.RETIRED:
                        return True
                return False
            case ScheduledFeatureViewSnapshotStatus.PUBLISHED:
                match next_:
                    case ScheduledFeatureViewSnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledFeatureViewSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled feature view snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.capacity), 2)

    def copy(self) -> ScheduledFeatureViewSnapshot:
        return ScheduledFeatureViewSnapshot(
            code=self.code,
            name=self.name,
            description=self.description,
            expires_at=self.expires_at,
            row_count=self.row_count,
            capacity=self.capacity,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_feature_view_snapshot(code: str, name: str) -> ScheduledFeatureViewSnapshot:
    """Starts a scheduled feature view snapshot in status created."""
    return ScheduledFeatureViewSnapshot(
        code=code,
        name=name,
        description="",
        expires_at=0,
        row_count=0,
        capacity=0,
        ends_at=0,
        status=ScheduledFeatureViewSnapshotStatus.CREATED,
    )


class ScheduledFeatureViewSnapshotRule(Protocol):
    """A rule a scheduled feature view snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]: ...


@dataclass
class ScheduledFeatureViewSnapshotCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewSnapshotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledFeatureViewSnapshotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewSnapshotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewSnapshotRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewSnapshotValidator:
    """Runs every rule of a scheduled feature view snapshot."""

    rules: list[ScheduledFeatureViewSnapshotRule]

    def validate(self, item: ScheduledFeatureViewSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledFeatureViewSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledFeatureViewSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_feature_view_snapshot_validator() -> ScheduledFeatureViewSnapshotValidator:
    return ScheduledFeatureViewSnapshotValidator(
        rules=[ScheduledFeatureViewSnapshotCapacityRangeRule(min=80, max=86400), ScheduledFeatureViewSnapshotRequiredCodeRule(message="scheduled feature view snapshot needs a value"), ScheduledFeatureViewSnapshotEndsAtRangeRule(min=120, max=1000), ScheduledFeatureViewSnapshotExpiresAtRangeRule(min=16, max=80), ScheduledFeatureViewSnapshotRowCountRangeRule(min=16, max=64)],
    )


class ScheduledFeatureViewSnapshotStore(Protocol):
    """Keeps scheduled feature view snapshots by code."""

    def find(self, code: str) -> ScheduledFeatureViewSnapshot | None: ...

    def save(self, item: ScheduledFeatureViewSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledFeatureViewSnapshot]: ...


@dataclass
class MemoryScheduledFeatureViewSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledFeatureViewSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledFeatureViewSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledFeatureViewSnapshot) -> None:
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

    def list(self) -> list[ScheduledFeatureViewSnapshot]:
        out: list[ScheduledFeatureViewSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_feature_view_snapshot_store() -> ScheduledFeatureViewSnapshotStore:
    return MemoryScheduledFeatureViewSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledFeatureViewSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledFeatureViewSnapshotStore
    entries: dict[str, ScheduledFeatureViewSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledFeatureViewSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledFeatureViewSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledFeatureViewSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledFeatureViewSnapshot]:
        return self.inner.list()


def new_cached_scheduled_feature_view_snapshot_store(
    inner: MemoryScheduledFeatureViewSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledFeatureViewSnapshotStore:
    return CachedScheduledFeatureViewSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledFeatureViewSnapshotQuery:
    """Selects scheduled feature view snapshots. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledFeatureViewSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledFeatureViewSnapshot]) -> list[ScheduledFeatureViewSnapshot]:
        matched: list[ScheduledFeatureViewSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_feature_view_snapshots(
    store: ScheduledFeatureViewSnapshotStore,
    query: ScheduledFeatureViewSnapshotQuery,
) -> list[ScheduledFeatureViewSnapshot]:
    return query.apply(store.list())


class ScheduledFeatureViewSnapshotAdjuster(Protocol):
    """One step of the scheduled feature view snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledFeatureViewSnapshot, value: float) -> float: ...


@dataclass
class RoundingScheduledFeatureViewSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledFeatureViewSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledFeatureViewSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledFeatureViewSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledFeatureViewSnapshotRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ScheduledFeatureViewSnapshot, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentScheduledFeatureViewSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledFeatureViewSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledFeatureViewSnapshotEngine:
    """Runs the scheduled feature view snapshot steps in order and keeps a trace of each."""

    steps: list[ScheduledFeatureViewSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledFeatureViewSnapshot) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ScheduledFeatureViewSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_feature_view_snapshot_engine(flags: Registry) -> ScheduledFeatureViewSnapshotEngine:
    return ScheduledFeatureViewSnapshotEngine(
        steps=[RoundingScheduledFeatureViewSnapshotAdjuster(step=0.5), FlaggedScheduledFeatureViewSnapshotAdjuster(flags=flags, flag="scheduled-feature-view-snapshot-batched", percent=-4.2), ScheduledFeatureViewSnapshotRowCountOffsetAdjuster(weight=1.42), PercentScheduledFeatureViewSnapshotAdjuster(percent=-20.8)],
        trace=[],
        floor=3.4,
        ceiling=19810.0,
    )


@dataclass
class ScheduledFeatureViewSnapshotReport:
    """Totals of scheduled feature view snapshots by name."""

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


def build_scheduled_feature_view_snapshot_report(
    title: str,
    items: list[ScheduledFeatureViewSnapshot],
    clock: Clock,
) -> ScheduledFeatureViewSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledFeatureViewSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_feature_view_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def scheduled_feature_view_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_scheduled_feature_view_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-feature-view-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_feature_view_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_rolling_shadow_templates_for_snapshot(items: list[RollingShadowTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_scheduled_feature_view_snapshots_from_template(
    items: list[RollingShadowTemplate],
) -> list[ScheduledFeatureViewSnapshot]:
    out: list[ScheduledFeatureViewSnapshot] = []
    for item in items:
        derived = new_scheduled_feature_view_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_scheduled_feature_view_snapshot(item: ScheduledFeatureViewSnapshot) -> str:
    return normalize_rolling_shadow_template_code(item.code)
