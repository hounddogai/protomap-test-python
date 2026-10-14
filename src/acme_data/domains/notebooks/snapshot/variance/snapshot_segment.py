"""Snapshot segments: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.manifests.cell_run_budget import CellRunBudget
from acme_data.domains.notebooks.cell_run.manifests.cell_run_quota import classify_cell_run_quota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SnapshotSegmentStatus(StrEnum):
    """Where a snapshot segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotSegment:
    """The record of a snapshot segment and its current status."""

    code: str
    label: str
    column: str
    category: str
    approved: bool
    updated_at: int
    country: str
    rate: float
    sequence: int
    status: SnapshotSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotSegmentStatus) -> bool:
        match self.status:
            case SnapshotSegmentStatus.REQUESTED:
                return next_ == SnapshotSegmentStatus.REVOKED or next_ == SnapshotSegmentStatus.EXPIRED
            case SnapshotSegmentStatus.GRANTED:
                match next_:
                    case SnapshotSegmentStatus.REVOKED | SnapshotSegmentStatus.EXPIRED:
                        return True
                return False
            case SnapshotSegmentStatus.REVOKED:
                return next_ == SnapshotSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: SnapshotSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_total(self) -> float:
        return round(self.rate - float(self.sequence), 2)

    def copy(self) -> SnapshotSegment:
        return SnapshotSegment(
            code=self.code,
            label=self.label,
            column=self.column,
            category=self.category,
            approved=self.approved,
            updated_at=self.updated_at,
            country=self.country,
            rate=self.rate,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_snapshot_segment(code: str, label: str) -> SnapshotSegment:
    """Starts a snapshot segment in status requested."""
    return SnapshotSegment(
        code=code,
        label=label,
        column="",
        category="",
        approved=False,
        updated_at=0,
        country="",
        rate=0.0,
        sequence=0,
        status=SnapshotSegmentStatus.REQUESTED,
    )


class SnapshotSegmentRule(Protocol):
    """A rule a snapshot segment must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotSegment) -> list[str]: ...


@dataclass
class SnapshotSegmentLabelLengthRule:
    max_length: int

    def check(self, item: SnapshotSegment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotSegmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotSegment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class SnapshotSegmentApprovedGuardRule:
    limit: int

    def check(self, item: SnapshotSegment) -> list[str]:
        if item.approved and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class SnapshotSegmentValidator:
    """Runs every rule of a snapshot segment."""

    rules: list[SnapshotSegmentRule]

    def validate(self, item: SnapshotSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_segment_validator() -> SnapshotSegmentValidator:
    return SnapshotSegmentValidator(
        rules=[SnapshotSegmentLabelLengthRule(max_length=32), SnapshotSegmentSequenceRangeRule(min=32, max=255), SnapshotSegmentApprovedGuardRule(limit=32)],
    )


class SnapshotSegmentStore(Protocol):
    """Keeps snapshot segments by code."""

    def find(self, code: str) -> SnapshotSegment | None: ...

    def save(self, item: SnapshotSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotSegment]: ...


@dataclass
class MemorySnapshotSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotSegment]
    order: list[str]

    def find(self, code: str) -> SnapshotSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotSegment) -> None:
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

    def list(self) -> list[SnapshotSegment]:
        out: list[SnapshotSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_segment_store() -> SnapshotSegmentStore:
    return MemorySnapshotSegmentStore(items={}, order=[])


@dataclass
class CachedSnapshotSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotSegmentStore
    entries: dict[str, SnapshotSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotSegment]:
        return self.inner.list()


def new_cached_snapshot_segment_store(
    inner: MemorySnapshotSegmentStore,
    ttl: int,
    clock: Clock,
) -> SnapshotSegmentStore:
    return CachedSnapshotSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotSegmentQuery:
    """Selects snapshot segments. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotSegment]) -> list[SnapshotSegment]:
        matched: list[SnapshotSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_segments(store: SnapshotSegmentStore, query: SnapshotSegmentQuery) -> list[SnapshotSegment]:
    return query.apply(store.list())


class SnapshotSegmentAdjuster(Protocol):
    """One step of the snapshot segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotSegment, value: float) -> float: ...


@dataclass
class CapSnapshotSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SnapshotSegmentRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedSnapshotSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSnapshotSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSnapshotSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategorySnapshotSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SnapshotSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotSegmentEngine:
    """Runs the snapshot segment steps in order and keeps a trace of each."""

    steps: list[SnapshotSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotSegment) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_segment_engine(flags: Registry) -> SnapshotSegmentEngine:
    return SnapshotSegmentEngine(
        steps=[CapSnapshotSegmentAdjuster(cap=41632.0), SnapshotSegmentRateOffsetAdjuster(weight=1.24), FlaggedSnapshotSegmentAdjuster(flags=flags, flag="snapshot-segment-manual", percent=-2.4), RoundingSnapshotSegmentAdjuster(step=0.25), MinimumSnapshotSegmentAdjuster(minimum=27.1), CategorySnapshotSegmentAdjuster(factors={"west": 0.76, "east": 1.15})],
        trace=[],
        floor=3.5,
        ceiling=26011.9,
    )


def normalize_snapshot_segment_code(code: str) -> str:
    """Puts a snapshot segment code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def snapshot_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_snapshot_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cell_run_budgets_for_segment(items: list[CellRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_snapshot_segments_from_budget(items: list[CellRunBudget]) -> list[SnapshotSegment]:
    out: list[SnapshotSegment] = []
    for item in items:
        derived = new_snapshot_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_snapshot_segment(item: SnapshotSegment) -> str:
    return classify_cell_run_quota(item.weighted_total())
