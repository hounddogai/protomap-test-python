"""Cursor adjustments: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.segment.backfill_tier import normalize_backfill_tier_code
from acme_data.domains.ingestion.backfill.segment.seasonal_backfill_score import SeasonalBackfillScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorAdjustmentStatus(StrEnum):
    """Where a cursor adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CursorAdjustment:
    """A cursor adjustment as the cursor team keeps it."""

    code: str
    name: str
    checksum: str
    feature_name: str
    owner_team: str
    updated_at: int
    owner_id: str
    status: CursorAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CursorAdjustmentStatus) -> bool:
        match self.status:
            case CursorAdjustmentStatus.PLANNED:
                return next_ == CursorAdjustmentStatus.SCHEDULED or next_ == CursorAdjustmentStatus.CANCELLED
            case CursorAdjustmentStatus.SCHEDULED:
                return next_ == CursorAdjustmentStatus.IN_PROGRESS
            case CursorAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case CursorAdjustmentStatus.COMPLETED | CursorAdjustmentStatus.CANCELLED:
                        return True
                return False
            case CursorAdjustmentStatus.COMPLETED:
                match next_:
                    case CursorAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> CursorAdjustment:
        return CursorAdjustment(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cursor_adjustment(code: str, name: str) -> CursorAdjustment:
    """Starts a cursor adjustment in status planned."""
    return CursorAdjustment(
        code=code,
        name=name,
        checksum="",
        feature_name="",
        owner_team="",
        updated_at=0,
        owner_id="",
        status=CursorAdjustmentStatus.PLANNED,
    )


class CursorAdjustmentStore(Protocol):
    """Keeps cursor adjustments by code."""

    def find(self, code: str) -> CursorAdjustment | None: ...

    def save(self, item: CursorAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorAdjustment]: ...


@dataclass
class MemoryCursorAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorAdjustment]
    order: list[str]

    def find(self, code: str) -> CursorAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorAdjustment) -> None:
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

    def list(self) -> list[CursorAdjustment]:
        out: list[CursorAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_adjustment_store() -> CursorAdjustmentStore:
    return MemoryCursorAdjustmentStore(items={}, order=[])


@dataclass
class CachedCursorAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorAdjustmentStore
    entries: dict[str, CursorAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorAdjustment]:
        return self.inner.list()


def new_cached_cursor_adjustment_store(
    inner: MemoryCursorAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> CursorAdjustmentStore:
    return CachedCursorAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorAdjustmentQuery:
    """Selects cursor adjustments. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorAdjustment]) -> list[CursorAdjustment]:
        matched: list[CursorAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_adjustments(store: CursorAdjustmentStore, query: CursorAdjustmentQuery) -> list[CursorAdjustment]:
    return query.apply(store.list())


class CursorAdjustmentFactor(Protocol):
    """One step of the cursor adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorAdjustment, value: float) -> float: ...


@dataclass
class PercentCursorAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCursorAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCursorAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCursorAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorAdjustmentUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingCursorAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CursorAdjustmentEngine:
    """Runs the cursor adjustment steps in order and keeps a trace of each."""

    steps: list[CursorAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CursorAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cursor_adjustment_engine(flags: Registry) -> CursorAdjustmentEngine:
    return CursorAdjustmentEngine(
        steps=[PercentCursorAdjustmentAdjuster(percent=-19.7), TieredCursorAdjustmentAdjuster(bounds=[449.0, 5400.0, 9000.0, 9369.0], rates=[1.16, 1.09, 0.85, 1.2]), MinimumCursorAdjustmentAdjuster(minimum=43.1), FlaggedCursorAdjustmentAdjuster(flags=flags, flag="cursor-adjustment-pending", percent=8.9), CursorAdjustmentUpdatedAtOffsetAdjuster(weight=0.18), RoundingCursorAdjustmentAdjuster(step=0.25)],
        trace=[],
        floor=0.8,
        ceiling=29005.3,
    )


@dataclass
class CursorAdjustmentView:
    """How screens and exports show a cursor adjustment."""

    code_text: str
    name_text: str
    checksum: str
    feature_name: str
    owner_team: str
    updated_at_text: str
    owner_id: str
    status_label: str


def to_cursor_adjustment_view(item: CursorAdjustment) -> CursorAdjustmentView:
    return CursorAdjustmentView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        checksum=truncate(item.checksum, 64),
        feature_name=item.feature_name,
        owner_team=truncate(item.owner_team, 40),
        updated_at_text=str(item.updated_at),
        owner_id=truncate(item.owner_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_adjustment_views(items: list[CursorAdjustment]) -> list[CursorAdjustmentView]:
    views: list[CursorAdjustmentView] = []
    for item in items:
        views.append(to_cursor_adjustment_view(item))
    return views


def sum_cursor_adjustment_view(view: CursorAdjustmentView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_updated_at)


@dataclass
class CursorAdjustmentReport:
    """Totals of cursor adjustments by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_cursor_adjustment_report(
    title: str,
    items: list[CursorAdjustment],
    clock: Clock,
) -> CursorAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CursorAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_cursor_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cursor_adjustment(score: float) -> str:
    """Names the band a cursor adjustment score falls in."""
    if score < 22.0:
        return "medium"
    if score < 47.7:
        return "low"
    if score < 55.1:
        return "critical"
    if score < 78.2:
        return "ok"
    return "minimal"


def summarize_seasonal_backfill_scores_for_adjustment(items: list[SeasonalBackfillScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_cursor_adjustments_from_score(items: list[SeasonalBackfillScore]) -> list[CursorAdjustment]:
    out: list[CursorAdjustment] = []
    for item in items:
        derived = new_cursor_adjustment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_cursor_adjustment(item: CursorAdjustment) -> str:
    return normalize_backfill_tier_code(item.code)
