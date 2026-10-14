"""Lenient idle cluster snapshots: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.cluster_digest.batched_idle_cluster_digest import (
    batched_idle_cluster_digest_bucket,
)
from acme_data.domains.costops.idle_cluster.cluster_digest.idle_cluster_segment import IdleClusterSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientIdleClusterSnapshotStatus(StrEnum):
    """Where a lenient idle cluster snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientIdleClusterSnapshot:
    """A lenient idle cluster snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    duration_minutes: int
    updated_at: int
    status: LenientIdleClusterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientIdleClusterSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientIdleClusterSnapshotStatus) -> bool:
        match self.status:
            case LenientIdleClusterSnapshotStatus.NEW:
                return next_ == LenientIdleClusterSnapshotStatus.QUEUED
            case LenientIdleClusterSnapshotStatus.QUEUED:
                return next_ == LenientIdleClusterSnapshotStatus.FAILED
            case LenientIdleClusterSnapshotStatus.RUNNING:
                match next_:
                    case LenientIdleClusterSnapshotStatus.FAILED:
                        return True
                return False
            case LenientIdleClusterSnapshotStatus.DONE:
                return next_ == LenientIdleClusterSnapshotStatus.FAILED
        return False

    def move_to(self, next_: LenientIdleClusterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient idle cluster snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.updated_at), 2)

    def copy(self) -> LenientIdleClusterSnapshot:
        return LenientIdleClusterSnapshot(
            code=self.code,
            label=self.label,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_idle_cluster_snapshot(code: str, label: str) -> LenientIdleClusterSnapshot:
    """Starts a lenient idle cluster snapshot in status new."""
    return LenientIdleClusterSnapshot(
        code=code,
        label=label,
        partition="",
        duration_minutes=0,
        updated_at=0,
        status=LenientIdleClusterSnapshotStatus.NEW,
    )


class LenientIdleClusterSnapshotRule(Protocol):
    """A rule a lenient idle cluster snapshot must pass. Check returns its problems, or none."""

    def check(self, item: LenientIdleClusterSnapshot) -> list[str]: ...


@dataclass
class LenientIdleClusterSnapshotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientIdleClusterSnapshot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientIdleClusterSnapshotPartitionLengthRule:
    max_length: int

    def check(self, item: LenientIdleClusterSnapshot) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientIdleClusterSnapshotRequiredLabelRule:
    message: str

    def check(self, item: LenientIdleClusterSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIdleClusterSnapshotRequiredPartitionRule:
    message: str

    def check(self, item: LenientIdleClusterSnapshot) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientIdleClusterSnapshotValidator:
    """Runs every rule of a lenient idle cluster snapshot."""

    rules: list[LenientIdleClusterSnapshotRule]

    def validate(self, item: LenientIdleClusterSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientIdleClusterSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientIdleClusterSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_idle_cluster_snapshot_validator() -> LenientIdleClusterSnapshotValidator:
    return LenientIdleClusterSnapshotValidator(
        rules=[LenientIdleClusterSnapshotDurationMinutesRangeRule(min=255, max=3600), LenientIdleClusterSnapshotPartitionLengthRule(max_length=80), LenientIdleClusterSnapshotRequiredLabelRule(message="lenient idle cluster snapshot needs an entry"), LenientIdleClusterSnapshotRequiredPartitionRule(message="lenient idle cluster snapshot needs an entry")],
    )


class LenientIdleClusterSnapshotStore(Protocol):
    """Keeps lenient idle cluster snapshots by code."""

    def find(self, code: str) -> LenientIdleClusterSnapshot | None: ...

    def save(self, item: LenientIdleClusterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientIdleClusterSnapshot]: ...


@dataclass
class MemoryLenientIdleClusterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientIdleClusterSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientIdleClusterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientIdleClusterSnapshot) -> None:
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

    def list(self) -> list[LenientIdleClusterSnapshot]:
        out: list[LenientIdleClusterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_idle_cluster_snapshot_store() -> LenientIdleClusterSnapshotStore:
    return MemoryLenientIdleClusterSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientIdleClusterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientIdleClusterSnapshotStore
    entries: dict[str, LenientIdleClusterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientIdleClusterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientIdleClusterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientIdleClusterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientIdleClusterSnapshot]:
        return self.inner.list()


def new_cached_lenient_idle_cluster_snapshot_store(
    inner: MemoryLenientIdleClusterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientIdleClusterSnapshotStore:
    return CachedLenientIdleClusterSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientIdleClusterSnapshotQuery:
    """Selects lenient idle cluster snapshots. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientIdleClusterSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientIdleClusterSnapshot]) -> list[LenientIdleClusterSnapshot]:
        matched: list[LenientIdleClusterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_idle_cluster_snapshots(
    store: LenientIdleClusterSnapshotStore,
    query: LenientIdleClusterSnapshotQuery,
) -> list[LenientIdleClusterSnapshot]:
    return query.apply(store.list())


class LenientIdleClusterSnapshotModifier(Protocol):
    """One step of the lenient idle cluster snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float: ...


@dataclass
class LabelLenientIdleClusterSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientIdleClusterSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientIdleClusterSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientIdleClusterSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientIdleClusterSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientIdleClusterSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientIdleClusterSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientIdleClusterSnapshotEngine:
    """Runs the lenient idle cluster snapshot steps in order and keeps a trace of each."""

    steps: list[LenientIdleClusterSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientIdleClusterSnapshot) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientIdleClusterSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_idle_cluster_snapshot_engine(flags: Registry) -> LenientIdleClusterSnapshotEngine:
    return LenientIdleClusterSnapshotEngine(
        steps=[LabelLenientIdleClusterSnapshotAdjuster(factors={"retail": 0.81, "online": 1.39}), PercentLenientIdleClusterSnapshotAdjuster(percent=23.5), RoundingLenientIdleClusterSnapshotAdjuster(step=1.0), TieredLenientIdleClusterSnapshotAdjuster(bounds=[280.0, 2304.0, 9410.0], rates=[0.87, 0.82, 0.89]), MinimumLenientIdleClusterSnapshotAdjuster(minimum=45.5), FlaggedLenientIdleClusterSnapshotAdjuster(flags=flags, flag="lenient-idle-cluster-snapshot-legacy", percent=0.3)],
        trace=[],
        floor=1.0,
        ceiling=78846.7,
    )


@dataclass
class LenientIdleClusterSnapshotView:
    """How screens and exports show a lenient idle cluster snapshot."""

    code: str
    label_text: str
    partition: str
    duration_minutes: str
    updated_at_text: str
    status_label: str


def to_lenient_idle_cluster_snapshot_view(item: LenientIdleClusterSnapshot) -> LenientIdleClusterSnapshotView:
    return LenientIdleClusterSnapshotView(
        code=item.code,
        label_text=item.label,
        partition=item.partition,
        duration_minutes=str(item.duration_minutes),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_idle_cluster_snapshot_views(
    items: list[LenientIdleClusterSnapshot],
) -> list[LenientIdleClusterSnapshotView]:
    views: list[LenientIdleClusterSnapshotView] = []
    for item in items:
        views.append(to_lenient_idle_cluster_snapshot_view(item))
    return views


def sum_lenient_idle_cluster_snapshot_view(view: LenientIdleClusterSnapshotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_duration_minutes) + float(parsed_updated_at)


@dataclass
class LenientIdleClusterSnapshotReport:
    """Totals of lenient idle cluster snapshots by label."""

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


def build_lenient_idle_cluster_snapshot_report(
    title: str,
    items: list[LenientIdleClusterSnapshot],
    clock: Clock,
) -> LenientIdleClusterSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientIdleClusterSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientIdleClusterSnapshotDesk:
    """Moves lenient idle cluster snapshots through their life cycle and keeps a journal of what it did."""

    store: LenientIdleClusterSnapshotStore
    validator: LenientIdleClusterSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: LenientIdleClusterSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient idle cluster snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientIdleClusterSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient idle cluster snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientIdleClusterSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient idle cluster snapshot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_idle_cluster_snapshot_desk(
    store: LenientIdleClusterSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> LenientIdleClusterSnapshotDesk:
    return LenientIdleClusterSnapshotDesk(
        store=store,
        validator=default_lenient_idle_cluster_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_idle_cluster_snapshot_engine(flags),
    )


def lenient_idle_cluster_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74050.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74050.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_idle_cluster_snapshot(score: float) -> str:
    """Names the band a lenient idle cluster snapshot score falls in."""
    if score < 2.2:
        return "minimal"
    if score < 22.7:
        return "low"
    if score < 38.5:
        return "medium"
    return "ok"


def probe_lenient_idle_cluster_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-idle-cluster-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_idle_cluster_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_idle_cluster_segments_for_snapshot(items: list[IdleClusterSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_idle_cluster_snapshots_from_segment(
    items: list[IdleClusterSegment],
) -> list[LenientIdleClusterSnapshot]:
    out: list[LenientIdleClusterSnapshot] = []
    for item in items:
        derived = new_lenient_idle_cluster_snapshot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_lenient_idle_cluster_snapshot(item: LenientIdleClusterSnapshot) -> str:
    return batched_idle_cluster_digest_bucket(item.net_total())
