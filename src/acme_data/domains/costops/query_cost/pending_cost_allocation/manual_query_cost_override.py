"""Manual query cost overrides: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualQueryCostOverrideStatus(StrEnum):
    """Where a manual query cost override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualQueryCostOverride:
    """A manual query cost override. Its code is unique within a tenant."""

    code: str
    name: str
    source: str
    ratio: float
    attributes: dict[str, str]
    expires_at: int
    bytes_scanned: int
    unit: str
    timezone: str
    summary: str
    amount: float
    status: ManualQueryCostOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostOverrideStatus) -> bool:
        match self.status:
            case ManualQueryCostOverrideStatus.CREATED:
                match next_:
                    case ManualQueryCostOverrideStatus.VALIDATED | ManualQueryCostOverrideStatus.PUBLISHED:
                        return True
                return False
            case ManualQueryCostOverrideStatus.VALIDATED:
                return next_ == ManualQueryCostOverrideStatus.RETIRED
            case ManualQueryCostOverrideStatus.PUBLISHED:
                return next_ == ManualQueryCostOverrideStatus.RETIRED
        return False

    def move_to(self, next_: ManualQueryCostOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual query cost override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.expires_at), 2)

    def copy(self) -> ManualQueryCostOverride:
        return ManualQueryCostOverride(
            code=self.code,
            name=self.name,
            source=self.source,
            ratio=self.ratio,
            attributes=self.attributes,
            expires_at=self.expires_at,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            timezone=self.timezone,
            summary=self.summary,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_query_cost_override(code: str, name: str) -> ManualQueryCostOverride:
    """Starts a manual query cost override in status created."""
    return ManualQueryCostOverride(
        code=code,
        name=name,
        source="",
        ratio=0.0,
        attributes={},
        expires_at=0,
        bytes_scanned=0,
        unit="",
        timezone="",
        summary="",
        amount=0.0,
        status=ManualQueryCostOverrideStatus.CREATED,
    )


class ManualQueryCostOverrideStore(Protocol):
    """Keeps manual query cost overrides by code."""

    def find(self, code: str) -> ManualQueryCostOverride | None: ...

    def save(self, item: ManualQueryCostOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostOverride]: ...


@dataclass
class MemoryManualQueryCostOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostOverride]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostOverride) -> None:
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

    def list(self) -> list[ManualQueryCostOverride]:
        out: list[ManualQueryCostOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_override_store() -> ManualQueryCostOverrideStore:
    return MemoryManualQueryCostOverrideStore(items={}, order=[])


@dataclass
class CachedManualQueryCostOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostOverrideStore
    entries: dict[str, ManualQueryCostOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostOverride]:
        return self.inner.list()


def new_cached_manual_query_cost_override_store(
    inner: MemoryManualQueryCostOverrideStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostOverrideStore:
    return CachedManualQueryCostOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostOverrideQuery:
    """Selects manual query cost overrides. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostOverride) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostOverride]) -> list[ManualQueryCostOverride]:
        matched: list[ManualQueryCostOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_overrides(
    store: ManualQueryCostOverrideStore,
    query: ManualQueryCostOverrideQuery,
) -> list[ManualQueryCostOverride]:
    return query.apply(store.list())


class ManualQueryCostOverrideModifier(Protocol):
    """One step of the manual query cost override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float: ...


@dataclass
class TieredManualQueryCostOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceManualQueryCostOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualQueryCostOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualQueryCostOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualQueryCostOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingManualQueryCostOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualQueryCostOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ManualQueryCostOverrideEngine:
    """Runs the manual query cost override steps in order and keeps a trace of each."""

    steps: list[ManualQueryCostOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualQueryCostOverride) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQueryCostOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_query_cost_override_engine() -> ManualQueryCostOverrideEngine:
    return ManualQueryCostOverrideEngine(
        steps=[TieredManualQueryCostOverrideAdjuster(bounds=[4434.0, 8848.0], rates=[1.08, 1.15]), SourceManualQueryCostOverrideAdjuster(factors={"north": 1.23, "west": 0.95}), PercentManualQueryCostOverrideAdjuster(percent=18.9), MinimumManualQueryCostOverrideAdjuster(minimum=45.5), CapManualQueryCostOverrideAdjuster(cap=38103.0), RoundingManualQueryCostOverrideAdjuster(step=0.25)],
        trace=[],
        floor=1.7,
        ceiling=95002.5,
    )


@dataclass
class ManualQueryCostOverrideReport:
    """Totals of manual query cost overrides by source."""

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


def build_manual_query_cost_override_report(
    title: str,
    items: list[ManualQueryCostOverride],
    clock: Clock,
) -> ManualQueryCostOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualQueryCostOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_query_cost_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16799.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16799.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_query_cost_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def manual_query_cost_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
