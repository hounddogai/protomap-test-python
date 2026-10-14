"""Lenient partition plan snapshots: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.override_item.regional_replay_override import (
    normalize_regional_replay_override_code,
)
from acme_data.domains.streaming.replay.override_item.scheduled_replay_bundle import ScheduledReplayBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientPartitionPlanSnapshotStatus(StrEnum):
    """Where a lenient partition plan snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientPartitionPlanSnapshot:
    """One lenient partition plan snapshot, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    version: int
    source: str
    discount: float
    schema_version: int
    created_at: int
    status: LenientPartitionPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientPartitionPlanSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientPartitionPlanSnapshotStatus) -> bool:
        match self.status:
            case LenientPartitionPlanSnapshotStatus.PLANNED:
                match next_:
                    case LenientPartitionPlanSnapshotStatus.IN_PROGRESS:
                        return True
                return False
            case LenientPartitionPlanSnapshotStatus.SCHEDULED:
                match next_:
                    case LenientPartitionPlanSnapshotStatus.IN_PROGRESS | LenientPartitionPlanSnapshotStatus.CANCELLED:
                        return True
                return False
            case LenientPartitionPlanSnapshotStatus.IN_PROGRESS:
                match next_:
                    case LenientPartitionPlanSnapshotStatus.COMPLETED | LenientPartitionPlanSnapshotStatus.CANCELLED:
                        return True
                return False
            case LenientPartitionPlanSnapshotStatus.COMPLETED:
                return next_ == LenientPartitionPlanSnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: LenientPartitionPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient partition plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) * self.discount, 2)

    def copy(self) -> LenientPartitionPlanSnapshot:
        return LenientPartitionPlanSnapshot(
            code=self.code,
            label=self.label,
            cost=self.cost,
            version=self.version,
            source=self.source,
            discount=self.discount,
            schema_version=self.schema_version,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_partition_plan_snapshot(code: str, label: str) -> LenientPartitionPlanSnapshot:
    """Starts a lenient partition plan snapshot in status planned."""
    return LenientPartitionPlanSnapshot(
        code=code,
        label=label,
        cost=0.0,
        version=0,
        source="",
        discount=0.0,
        schema_version=0,
        created_at=0,
        status=LenientPartitionPlanSnapshotStatus.PLANNED,
    )


class LenientPartitionPlanSnapshotRule(Protocol):
    """A rule a lenient partition plan snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]: ...


@dataclass
class LenientPartitionPlanSnapshotRequiredSourceRule:
    message: str

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientPartitionPlanSnapshotDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientPartitionPlanSnapshotVersionRangeRule:
    min: int
    max: int

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class LenientPartitionPlanSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientPartitionPlanSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanSnapshotRequiredLabelRule:
    message: str

    def check(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientPartitionPlanSnapshotValidator:
    """Runs every rule of a lenient partition plan snapshot."""

    rules: list[LenientPartitionPlanSnapshotRule]

    def validate(self, item: LenientPartitionPlanSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientPartitionPlanSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientPartitionPlanSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_partition_plan_snapshot_validator() -> LenientPartitionPlanSnapshotValidator:
    return LenientPartitionPlanSnapshotValidator(
        rules=[LenientPartitionPlanSnapshotRequiredSourceRule(message="lenient partition plan snapshot needs this field"), LenientPartitionPlanSnapshotDiscountRangeRule(min=2.6, max=4704.3), LenientPartitionPlanSnapshotVersionRangeRule(min=32, max=80), LenientPartitionPlanSnapshotCodePrefixRule(prefix="REF"), LenientPartitionPlanSnapshotCodeLengthRule(max_length=3600), LenientPartitionPlanSnapshotRequiredLabelRule(message="lenient partition plan snapshot needs an entry")],
    )


class LenientPartitionPlanSnapshotStore(Protocol):
    """Keeps lenient partition plan snapshots by code."""

    def find(self, code: str) -> LenientPartitionPlanSnapshot | None: ...

    def save(self, item: LenientPartitionPlanSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientPartitionPlanSnapshot]: ...


@dataclass
class MemoryLenientPartitionPlanSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientPartitionPlanSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientPartitionPlanSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientPartitionPlanSnapshot) -> None:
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

    def list(self) -> list[LenientPartitionPlanSnapshot]:
        out: list[LenientPartitionPlanSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_partition_plan_snapshot_store() -> LenientPartitionPlanSnapshotStore:
    return MemoryLenientPartitionPlanSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientPartitionPlanSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientPartitionPlanSnapshotStore
    entries: dict[str, LenientPartitionPlanSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientPartitionPlanSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientPartitionPlanSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientPartitionPlanSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientPartitionPlanSnapshot]:
        return self.inner.list()


def new_cached_lenient_partition_plan_snapshot_store(
    inner: MemoryLenientPartitionPlanSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientPartitionPlanSnapshotStore:
    return CachedLenientPartitionPlanSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientPartitionPlanSnapshotQuery:
    """Selects lenient partition plan snapshots. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientPartitionPlanSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientPartitionPlanSnapshot]) -> list[LenientPartitionPlanSnapshot]:
        matched: list[LenientPartitionPlanSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_partition_plan_snapshots(
    store: LenientPartitionPlanSnapshotStore,
    query: LenientPartitionPlanSnapshotQuery,
) -> list[LenientPartitionPlanSnapshot]:
    return query.apply(store.list())


class LenientPartitionPlanSnapshotAdjuster(Protocol):
    """One step of the lenient partition plan snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float: ...


@dataclass
class PercentLenientPartitionPlanSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientPartitionPlanSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientPartitionPlanSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientPartitionPlanSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientPartitionPlanSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientPartitionPlanSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientPartitionPlanSnapshotEngine:
    """Runs the lenient partition plan snapshot steps in order and keeps a trace of each."""

    steps: list[LenientPartitionPlanSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientPartitionPlanSnapshot) -> float:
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

    def evaluate_all(self, items: list[LenientPartitionPlanSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_partition_plan_snapshot_engine() -> LenientPartitionPlanSnapshotEngine:
    return LenientPartitionPlanSnapshotEngine(
        steps=[PercentLenientPartitionPlanSnapshotAdjuster(percent=0.2), MinimumLenientPartitionPlanSnapshotAdjuster(minimum=35.2), CapLenientPartitionPlanSnapshotAdjuster(cap=6881.0), RoundingLenientPartitionPlanSnapshotAdjuster(step=5.0), TieredLenientPartitionPlanSnapshotAdjuster(bounds=[3236.0, 4095.0], rates=[1.01, 0.85])],
        trace=[],
        floor=4.2,
        ceiling=64452.4,
    )


@dataclass
class LenientPartitionPlanSnapshotReport:
    """Totals of lenient partition plan snapshots by source."""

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


def build_lenient_partition_plan_snapshot_report(
    title: str,
    items: list[LenientPartitionPlanSnapshot],
    clock: Clock,
) -> LenientPartitionPlanSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientPartitionPlanSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_partition_plan_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_partition_plan_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60559.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60559.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_partition_plan_snapshot(score: float) -> str:
    """Names the band a lenient partition plan snapshot score falls in."""
    if score < 61.7:
        return "critical"
    if score < 77.9:
        return "minimal"
    if score < 85.9:
        return "medium"
    if score < 96.6:
        return "ok"
    return "high"


def summarize_scheduled_replay_bundles_for_snapshot(items: list[ScheduledReplayBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_lenient_partition_plan_snapshots_from_bundle(
    items: list[ScheduledReplayBundle],
) -> list[LenientPartitionPlanSnapshot]:
    out: list[LenientPartitionPlanSnapshot] = []
    for item in items:
        derived = new_lenient_partition_plan_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_lenient_partition_plan_snapshot(item: LenientPartitionPlanSnapshot) -> str:
    return normalize_regional_replay_override_code(item.code)
