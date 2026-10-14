"""Purpose snapshots: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.entry.access_request_digest import AccessRequestDigest
from acme_data.domains.governance.access_request.entry.access_request_preference import (
    access_request_preference_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeSnapshotStatus(StrEnum):
    """Where a purpose snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PurposeSnapshot:
    """The record of a purpose snapshot and its current status."""

    code: str
    title: str
    approved: bool
    partition: str
    visible: bool
    attempts: int
    expires_at: int
    minimum: float
    model_id: str
    status: PurposeSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeSnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeSnapshotStatus) -> bool:
        match self.status:
            case PurposeSnapshotStatus.CREATED:
                return next_ == PurposeSnapshotStatus.RETIRED
            case PurposeSnapshotStatus.VALIDATED:
                return next_ == PurposeSnapshotStatus.PUBLISHED or next_ == PurposeSnapshotStatus.RETIRED
            case PurposeSnapshotStatus.PUBLISHED:
                return next_ == PurposeSnapshotStatus.RETIRED
        return False

    def move_to(self, next_: PurposeSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.attempts) * self.minimum, 2)

    def copy(self) -> PurposeSnapshot:
        return PurposeSnapshot(
            code=self.code,
            title=self.title,
            approved=self.approved,
            partition=self.partition,
            visible=self.visible,
            attempts=self.attempts,
            expires_at=self.expires_at,
            minimum=self.minimum,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_purpose_snapshot(code: str, title: str) -> PurposeSnapshot:
    """Starts a purpose snapshot in status created."""
    return PurposeSnapshot(
        code=code,
        title=title,
        approved=False,
        partition="",
        visible=False,
        attempts=0,
        expires_at=0,
        minimum=0.0,
        model_id="",
        status=PurposeSnapshotStatus.CREATED,
    )


class PurposeSnapshotRule(Protocol):
    """A rule a purpose snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PurposeSnapshot) -> list[str]: ...


@dataclass
class PurposeSnapshotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeSnapshot) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeSnapshotPartitionLengthRule:
    max_length: int

    def check(self, item: PurposeSnapshot) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeSnapshotRequiredTitleRule:
    message: str

    def check(self, item: PurposeSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: PurposeSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeSnapshotValidator:
    """Runs every rule of a purpose snapshot."""

    rules: list[PurposeSnapshotRule]

    def validate(self, item: PurposeSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_snapshot_validator() -> PurposeSnapshotValidator:
    return PurposeSnapshotValidator(
        rules=[PurposeSnapshotExpiresAtRangeRule(min=32, max=120), PurposeSnapshotPartitionLengthRule(max_length=64), PurposeSnapshotRequiredTitleRule(message="purpose snapshot needs this field"), PurposeSnapshotCodeLengthRule(max_length=80)],
    )


class PurposeSnapshotStore(Protocol):
    """Keeps purpose snapshots by code."""

    def find(self, code: str) -> PurposeSnapshot | None: ...

    def save(self, item: PurposeSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeSnapshot]: ...


@dataclass
class MemoryPurposeSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeSnapshot]
    order: list[str]

    def find(self, code: str) -> PurposeSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeSnapshot) -> None:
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

    def list(self) -> list[PurposeSnapshot]:
        out: list[PurposeSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_snapshot_store() -> PurposeSnapshotStore:
    return MemoryPurposeSnapshotStore(items={}, order=[])


@dataclass
class CachedPurposeSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeSnapshotStore
    entries: dict[str, PurposeSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeSnapshot]:
        return self.inner.list()


def new_cached_purpose_snapshot_store(
    inner: MemoryPurposeSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PurposeSnapshotStore:
    return CachedPurposeSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeSnapshotQuery:
    """Selects purpose snapshots. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeSnapshot]) -> list[PurposeSnapshot]:
        matched: list[PurposeSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_snapshots(store: PurposeSnapshotStore, query: PurposeSnapshotQuery) -> list[PurposeSnapshot]:
    return query.apply(store.list())


class PurposeSnapshotFactor(Protocol):
    """One step of the purpose snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeSnapshot, value: float) -> float: ...


@dataclass
class RoundingPurposeSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePurposeSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PurposeSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPurposeSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PurposeSnapshotEngine:
    """Runs the purpose snapshot steps in order and keeps a trace of each."""

    steps: list[PurposeSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PurposeSnapshot) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_purpose_snapshot_engine() -> PurposeSnapshotEngine:
    return PurposeSnapshotEngine(
        steps=[RoundingPurposeSnapshotAdjuster(step=0.25), TitlePurposeSnapshotAdjuster(factors={"central": 0.77}), CapPurposeSnapshotAdjuster(cap=6440.0)],
        trace=[],
        floor=2.2,
        ceiling=66959.8,
    )


@dataclass
class PurposeSnapshotView:
    """How screens and exports show a purpose snapshot."""

    code: str
    title: str
    approved: str
    partition_text: str
    visible: str
    attempts: str
    expires_at: str
    minimum_text: str
    model_id_text: str
    status_label: str


def to_purpose_snapshot_view(item: PurposeSnapshot) -> PurposeSnapshotView:
    return PurposeSnapshotView(
        code=truncate(item.code, 64),
        title=item.title,
        approved=f"{item.approved}",
        partition_text=item.partition,
        visible=f"{item.visible}",
        attempts=str(item.attempts),
        expires_at=str(item.expires_at),
        minimum_text=format(item.minimum, ".2f"),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_snapshot_views(items: list[PurposeSnapshot]) -> list[PurposeSnapshotView]:
    views: list[PurposeSnapshotView] = []
    for item in items:
        views.append(to_purpose_snapshot_view(item))
    return views


def sum_purpose_snapshot_view(view: PurposeSnapshotView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_expires_at = int(view.expires_at)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_attempts) + float(parsed_expires_at) + parsed_minimum


@dataclass
class PurposeSnapshotReport:
    """Totals of purpose snapshots by title."""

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


def build_purpose_snapshot_report(title: str, items: list[PurposeSnapshot], clock: Clock) -> PurposeSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PurposeSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_purpose_snapshot(score: float) -> str:
    """Names the band a purpose snapshot score falls in."""
    if score < 51.4:
        return "ok"
    if score < 65.8:
        return "high"
    if score < 99.2:
        return "low"
    return "minimal"


def purpose_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_access_request_digests_for_snapshot(items: list[AccessRequestDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_purpose_snapshots_from_digest(items: list[AccessRequestDigest]) -> list[PurposeSnapshot]:
    out: list[PurposeSnapshot] = []
    for item in items:
        derived = new_purpose_snapshot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def derive_purpose_snapshot(item: PurposeSnapshot) -> float:
    return access_request_preference_weight(7, True)
