"""Lenient sync run cycles: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_adjustment.manual_connector_adjustment import (
    manual_connector_adjustment_weight,
)
from acme_data.domains.ingestion.connector.connector_adjustment.seasonal_connector_request import (
    SeasonalConnectorRequest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientSyncRunCycleStatus(StrEnum):
    """Where a lenient sync run cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientSyncRunCycle:
    """One lenient sync run cycle, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    title: str
    owner_id: str
    sample_rate: float
    freshness_hours: int
    limit: int
    quantity: int
    null_ratio: float
    status: LenientSyncRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSyncRunCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientSyncRunCycleStatus) -> bool:
        match self.status:
            case LenientSyncRunCycleStatus.IDLE:
                return next_ == LenientSyncRunCycleStatus.READY or next_ == LenientSyncRunCycleStatus.STOPPED
            case LenientSyncRunCycleStatus.WARMING:
                return next_ == LenientSyncRunCycleStatus.DRAINING
            case LenientSyncRunCycleStatus.READY:
                return next_ == LenientSyncRunCycleStatus.DRAINING or next_ == LenientSyncRunCycleStatus.STOPPED
            case LenientSyncRunCycleStatus.DRAINING:
                return next_ == LenientSyncRunCycleStatus.STOPPED
        return False

    def move_to(self, next_: LenientSyncRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient sync run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.starts_at) * float(self.quantity), 2)

    def copy(self) -> LenientSyncRunCycle:
        return LenientSyncRunCycle(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            title=self.title,
            owner_id=self.owner_id,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            limit=self.limit,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_sync_run_cycle(code: str, label: str) -> LenientSyncRunCycle:
    """Starts a lenient sync run cycle in status idle."""
    return LenientSyncRunCycle(
        code=code,
        label=label,
        starts_at=0,
        title="",
        owner_id="",
        sample_rate=0.0,
        freshness_hours=0,
        limit=0,
        quantity=0,
        null_ratio=0.0,
        status=LenientSyncRunCycleStatus.IDLE,
    )


class LenientSyncRunCycleRule(Protocol):
    """A rule a lenient sync run cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientSyncRunCycle) -> list[str]: ...


@dataclass
class LenientSyncRunCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LenientSyncRunCycle) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSyncRunCycleRequiredCodeRule:
    message: str

    def check(self, item: LenientSyncRunCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSyncRunCycleCodeLengthRule:
    max_length: int

    def check(self, item: LenientSyncRunCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSyncRunCycleValidator:
    """Runs every rule of a lenient sync run cycle."""

    rules: list[LenientSyncRunCycleRule]

    def validate(self, item: LenientSyncRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSyncRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSyncRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_sync_run_cycle_validator() -> LenientSyncRunCycleValidator:
    return LenientSyncRunCycleValidator(
        rules=[LenientSyncRunCycleFreshnessHoursRangeRule(min=64, max=1000), LenientSyncRunCycleRequiredCodeRule(message="lenient sync run cycle needs this field"), LenientSyncRunCycleCodeLengthRule(max_length=32)],
    )


class LenientSyncRunCycleStore(Protocol):
    """Keeps lenient sync run cycles by code."""

    def find(self, code: str) -> LenientSyncRunCycle | None: ...

    def save(self, item: LenientSyncRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSyncRunCycle]: ...


@dataclass
class MemoryLenientSyncRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSyncRunCycle]
    order: list[str]

    def find(self, code: str) -> LenientSyncRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSyncRunCycle) -> None:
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

    def list(self) -> list[LenientSyncRunCycle]:
        out: list[LenientSyncRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_sync_run_cycle_store() -> LenientSyncRunCycleStore:
    return MemoryLenientSyncRunCycleStore(items={}, order=[])


@dataclass
class CachedLenientSyncRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSyncRunCycleStore
    entries: dict[str, LenientSyncRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSyncRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSyncRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSyncRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSyncRunCycle]:
        return self.inner.list()


def new_cached_lenient_sync_run_cycle_store(
    inner: MemoryLenientSyncRunCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientSyncRunCycleStore:
    return CachedLenientSyncRunCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSyncRunCycleQuery:
    """Selects lenient sync run cycles. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSyncRunCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSyncRunCycle]) -> list[LenientSyncRunCycle]:
        matched: list[LenientSyncRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_sync_run_cycles(
    store: LenientSyncRunCycleStore,
    query: LenientSyncRunCycleQuery,
) -> list[LenientSyncRunCycle]:
    return query.apply(store.list())


class LenientSyncRunCycleModifier(Protocol):
    """One step of the lenient sync run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSyncRunCycle, value: float) -> float: ...


@dataclass
class CapLenientSyncRunCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientSyncRunCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientSyncRunCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientSyncRunCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientSyncRunCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientSyncRunCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSyncRunCycleEngine:
    """Runs the lenient sync run cycle steps in order and keeps a trace of each."""

    steps: list[LenientSyncRunCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientSyncRunCycle) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LenientSyncRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_sync_run_cycle_engine() -> LenientSyncRunCycleEngine:
    return LenientSyncRunCycleEngine(
        steps=[CapLenientSyncRunCycleAdjuster(cap=8210.0), TieredLenientSyncRunCycleAdjuster(bounds=[7516.0, 7955.0, 8068.0, 8092.0], rates=[1.13, 1.18, 1.04, 1.17]), PercentLenientSyncRunCycleAdjuster(percent=-10.0)],
        trace=[],
        floor=1.0,
        ceiling=65069.9,
    )


@dataclass
class LenientSyncRunCycleView:
    """How screens and exports show a lenient sync run cycle."""

    code_text: str
    label: str
    starts_at: str
    title_text: str
    owner_id: str
    sample_rate: str
    freshness_hours: str
    limit_text: str
    quantity: str
    null_ratio: str
    status_label: str


def to_lenient_sync_run_cycle_view(item: LenientSyncRunCycle) -> LenientSyncRunCycleView:
    return LenientSyncRunCycleView(
        code_text=item.code,
        label=item.label,
        starts_at=str(item.starts_at),
        title_text=item.title,
        owner_id=item.owner_id,
        sample_rate=format(item.sample_rate, ".2f"),
        freshness_hours=str(item.freshness_hours),
        limit_text=str(item.limit),
        quantity=str(item.quantity),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_sync_run_cycle_views(items: list[LenientSyncRunCycle]) -> list[LenientSyncRunCycleView]:
    views: list[LenientSyncRunCycleView] = []
    for item in items:
        views.append(to_lenient_sync_run_cycle_view(item))
    return views


def sum_lenient_sync_run_cycle_view(view: LenientSyncRunCycleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_starts_at) + parsed_sample_rate + float(parsed_freshness_hours)


@dataclass
class LenientSyncRunCycleReport:
    """Totals of lenient sync run cycles by label."""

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


def build_lenient_sync_run_cycle_report(
    title: str,
    items: list[LenientSyncRunCycle],
    clock: Clock,
) -> LenientSyncRunCycleReport:
    groups: dict[str, list[LenientSyncRunCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientSyncRunCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LenientSyncRunCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_sync_run_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_lenient_sync_run_cycle(score: float) -> str:
    """Names the band a lenient sync run cycle score falls in."""
    if score < 16.3:
        return "low"
    if score < 46.7:
        return "ok"
    return "elevated"


def lenient_sync_run_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_sync_run_cycle_code(code: str) -> str:
    """Puts a lenient sync run cycle code in its canonical LSRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSRC-"):
        return clean
    return f"LSRC-{clean.replace(' ', '-')}"


def summarize_seasonal_connector_requests_for_cycle(items: list[SeasonalConnectorRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_lenient_sync_run_cycles_from_request(items: list[SeasonalConnectorRequest]) -> list[LenientSyncRunCycle]:
    out: list[LenientSyncRunCycle] = []
    for item in items:
        derived = new_lenient_sync_run_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_lenient_sync_run_cycle(item: LenientSyncRunCycle) -> float:
    return manual_connector_adjustment_weight(2, True)
