"""Regional retention plans: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalRetentionPlanStatus(StrEnum):
    """Where a regional retention plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalRetentionPlan:
    """The record of a regional retention plan and its current status."""

    code: str
    label: str
    sequence: int
    drift: float
    created_at: int
    source: str
    row_count: int
    updated_at: int
    locale: str
    version: int
    status: RegionalRetentionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRetentionPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalRetentionPlanStatus) -> bool:
        match self.status:
            case RegionalRetentionPlanStatus.OPEN:
                match next_:
                    case RegionalRetentionPlanStatus.RESOLVED | RegionalRetentionPlanStatus.REOPENED:
                        return True
                return False
            case RegionalRetentionPlanStatus.IN_REVIEW:
                return next_ == RegionalRetentionPlanStatus.RESOLVED or next_ == RegionalRetentionPlanStatus.ARCHIVED
            case RegionalRetentionPlanStatus.RESOLVED:
                return next_ == RegionalRetentionPlanStatus.REOPENED or next_ == RegionalRetentionPlanStatus.ARCHIVED
            case RegionalRetentionPlanStatus.REOPENED:
                match next_:
                    case RegionalRetentionPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRetentionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional retention plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(self.drift - float(self.row_count), 2)

    def copy(self) -> RegionalRetentionPlan:
        return RegionalRetentionPlan(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            drift=self.drift,
            created_at=self.created_at,
            source=self.source,
            row_count=self.row_count,
            updated_at=self.updated_at,
            locale=self.locale,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_retention_plan(code: str, label: str) -> RegionalRetentionPlan:
    """Starts a regional retention plan in status open."""
    return RegionalRetentionPlan(
        code=code,
        label=label,
        sequence=0,
        drift=0.0,
        created_at=0,
        source="",
        row_count=0,
        updated_at=0,
        locale="",
        version=0,
        status=RegionalRetentionPlanStatus.OPEN,
    )


class RegionalRetentionPlanStore(Protocol):
    """Keeps regional retention plans by code."""

    def find(self, code: str) -> RegionalRetentionPlan | None: ...

    def save(self, item: RegionalRetentionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRetentionPlan]: ...


@dataclass
class MemoryRegionalRetentionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRetentionPlan]
    order: list[str]

    def find(self, code: str) -> RegionalRetentionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRetentionPlan) -> None:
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

    def list(self) -> list[RegionalRetentionPlan]:
        out: list[RegionalRetentionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_retention_plan_store() -> RegionalRetentionPlanStore:
    return MemoryRegionalRetentionPlanStore(items={}, order=[])


@dataclass
class CachedRegionalRetentionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRetentionPlanStore
    entries: dict[str, RegionalRetentionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRetentionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRetentionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRetentionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRetentionPlan]:
        return self.inner.list()


def new_cached_regional_retention_plan_store(
    inner: MemoryRegionalRetentionPlanStore,
    ttl: int,
    clock: Clock,
) -> RegionalRetentionPlanStore:
    return CachedRegionalRetentionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRetentionPlanQuery:
    """Selects regional retention plans. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRetentionPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRetentionPlan]) -> list[RegionalRetentionPlan]:
        matched: list[RegionalRetentionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_retention_plans(
    store: RegionalRetentionPlanStore,
    query: RegionalRetentionPlanQuery,
) -> list[RegionalRetentionPlan]:
    return query.apply(store.list())


class RegionalRetentionPlanModifier(Protocol):
    """One step of the regional retention plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float: ...


@dataclass
class CapRegionalRetentionPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalRetentionPlanVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RoundingRegionalRetentionPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalRetentionPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalRetentionPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalRetentionPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalRetentionPlanEngine:
    """Runs the regional retention plan steps in order and keeps a trace of each."""

    steps: list[RegionalRetentionPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalRetentionPlan) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RegionalRetentionPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_retention_plan_engine(flags: Registry) -> RegionalRetentionPlanEngine:
    return RegionalRetentionPlanEngine(
        steps=[CapRegionalRetentionPlanAdjuster(cap=43456.0), RegionalRetentionPlanVersionOffsetAdjuster(weight=0.36), RoundingRegionalRetentionPlanAdjuster(step=5.0), MinimumRegionalRetentionPlanAdjuster(minimum=49.5), FlaggedRegionalRetentionPlanAdjuster(flags=flags, flag="regional-retention-plan-weighted", percent=8.2)],
        trace=[],
        floor=3.8,
        ceiling=88571.2,
    )


@dataclass
class RegionalRetentionPlanView:
    """How screens and exports show a regional retention plan."""

    code: str
    label: str
    sequence: str
    drift: str
    created_at: str
    source: str
    row_count: str
    updated_at_text: str
    locale_text: str
    version_text: str
    status_label: str


def to_regional_retention_plan_view(item: RegionalRetentionPlan) -> RegionalRetentionPlanView:
    return RegionalRetentionPlanView(
        code=truncate(item.code, 40),
        label=item.label,
        sequence=str(item.sequence),
        drift=format(item.drift, ".2f"),
        created_at=str(item.created_at),
        source=item.source,
        row_count=str(item.row_count),
        updated_at_text=str(item.updated_at),
        locale_text=truncate(item.locale, 40),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_regional_retention_plan_views(items: list[RegionalRetentionPlan]) -> list[RegionalRetentionPlanView]:
    views: list[RegionalRetentionPlanView] = []
    for item in items:
        views.append(to_regional_retention_plan_view(item))
    return views


def sum_regional_retention_plan_view(view: RegionalRetentionPlanView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_drift = float(view.drift)
    parsed_created_at = int(view.created_at)
    return float(parsed_sequence) + parsed_drift + float(parsed_created_at)


@dataclass
class RegionalRetentionPlanReport:
    """Totals of regional retention plans by source."""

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


def build_regional_retention_plan_report(
    title: str,
    items: list[RegionalRetentionPlan],
    clock: Clock,
) -> RegionalRetentionPlanReport:
    groups: dict[str, list[RegionalRetentionPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalRetentionPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return RegionalRetentionPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_retention_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56008.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56008.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_retention_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_regional_retention_plan(score: float) -> str:
    """Names the band a regional retention plan score falls in."""
    if score < 20.2:
        return "ok"
    if score < 22.6:
        return "low"
    return "critical"
