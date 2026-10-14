"""Tiered connector tiers: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.estimate.tiered_backfill_segment import tiered_backfill_segment_bucket
from acme_data.domains.ingestion.backfill.estimate.weighted_backfill_mapping import WeightedBackfillMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredConnectorTierStatus(StrEnum):
    """Where a tiered connector tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredConnectorTier:
    """One tiered connector tier, with what the planners need to act on it."""

    code: str
    label: str
    summary: str
    rate: float
    segment: str
    approved: bool
    status: TieredConnectorTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorTierStatus) -> bool:
        match self.status:
            case TieredConnectorTierStatus.PLANNED:
                match next_:
                    case TieredConnectorTierStatus.IN_PROGRESS | TieredConnectorTierStatus.CANCELLED:
                        return True
                return False
            case TieredConnectorTierStatus.SCHEDULED:
                match next_:
                    case TieredConnectorTierStatus.IN_PROGRESS | TieredConnectorTierStatus.CANCELLED:
                        return True
                return False
            case TieredConnectorTierStatus.IN_PROGRESS:
                match next_:
                    case TieredConnectorTierStatus.COMPLETED:
                        return True
                return False
            case TieredConnectorTierStatus.COMPLETED:
                return next_ == TieredConnectorTierStatus.CANCELLED
        return False

    def move_to(self, next_: TieredConnectorTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> TieredConnectorTier:
        return TieredConnectorTier(
            code=self.code,
            label=self.label,
            summary=self.summary,
            rate=self.rate,
            segment=self.segment,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_connector_tier(code: str, label: str) -> TieredConnectorTier:
    """Starts a tiered connector tier in status planned."""
    return TieredConnectorTier(
        code=code,
        label=label,
        summary="",
        rate=0.0,
        segment="",
        approved=False,
        status=TieredConnectorTierStatus.PLANNED,
    )


class TieredConnectorTierStore(Protocol):
    """Keeps tiered connector tiers by code."""

    def find(self, code: str) -> TieredConnectorTier | None: ...

    def save(self, item: TieredConnectorTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorTier]: ...


@dataclass
class MemoryTieredConnectorTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorTier]
    order: list[str]

    def find(self, code: str) -> TieredConnectorTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorTier) -> None:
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

    def list(self) -> list[TieredConnectorTier]:
        out: list[TieredConnectorTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_tier_store() -> TieredConnectorTierStore:
    return MemoryTieredConnectorTierStore(items={}, order=[])


@dataclass
class CachedTieredConnectorTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorTierStore
    entries: dict[str, TieredConnectorTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorTier]:
        return self.inner.list()


def new_cached_tiered_connector_tier_store(
    inner: MemoryTieredConnectorTierStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorTierStore:
    return CachedTieredConnectorTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorTierQuery:
    """Selects tiered connector tiers. Empty fields match all."""

    segment: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorTier) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorTier]) -> list[TieredConnectorTier]:
        matched: list[TieredConnectorTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_tiers(
    store: TieredConnectorTierStore,
    query: TieredConnectorTierQuery,
) -> list[TieredConnectorTier]:
    return query.apply(store.list())


class TieredConnectorTierFactor(Protocol):
    """One step of the tiered connector tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConnectorTier, value: float) -> float: ...


@dataclass
class TieredTieredConnectorTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredConnectorTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredConnectorTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredConnectorTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredConnectorTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConnectorTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConnectorTierRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredConnectorTier, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class SegmentTieredConnectorTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredConnectorTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredConnectorTierEngine:
    """Runs the tiered connector tier steps in order and keeps a trace of each."""

    steps: list[TieredConnectorTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredConnectorTier) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredConnectorTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_connector_tier_engine() -> TieredConnectorTierEngine:
    return TieredConnectorTierEngine(
        steps=[TieredTieredConnectorTierAdjuster(bounds=[2015.0, 6165.0], rates=[1.16, 0.88]), PercentTieredConnectorTierAdjuster(percent=2.6), RoundingTieredConnectorTierAdjuster(step=5.0), TieredConnectorTierRateOffsetAdjuster(weight=1.54), SegmentTieredConnectorTierAdjuster(factors={"central": 1.32, "east": 0.85, "south": 0.78})],
        trace=[],
        floor=0.8,
        ceiling=56785.1,
    )


@dataclass
class TieredConnectorTierView:
    """How screens and exports show a tiered connector tier."""

    code: str
    label_text: str
    summary_text: str
    rate: str
    segment: str
    approved: str
    status_label: str


def to_tiered_connector_tier_view(item: TieredConnectorTier) -> TieredConnectorTierView:
    return TieredConnectorTierView(
        code=item.code,
        label_text=item.label,
        summary_text=item.summary,
        rate=format(item.rate, ".2f"),
        segment=truncate(item.segment, 80),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_tiered_connector_tier_views(items: list[TieredConnectorTier]) -> list[TieredConnectorTierView]:
    views: list[TieredConnectorTierView] = []
    for item in items:
        views.append(to_tiered_connector_tier_view(item))
    return views


def sum_tiered_connector_tier_view(view: TieredConnectorTierView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class TieredConnectorTierReport:
    """Totals of tiered connector tiers by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_tiered_connector_tier_report(
    title: str,
    items: list[TieredConnectorTier],
    clock: Clock,
) -> TieredConnectorTierReport:
    groups: dict[str, list[TieredConnectorTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConnectorTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredConnectorTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_connector_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_tiered_connector_tier_code(code: str) -> str:
    """Puts a tiered connector tier code in its canonical TCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCT-"):
        return clean
    return f"TCT-{clean.replace(' ', '-')}"


def summarize_weighted_backfill_mappings_for_tier(items: list[WeightedBackfillMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tiered_connector_tiers_from_mapping(items: list[WeightedBackfillMapping]) -> list[TieredConnectorTier]:
    out: list[TieredConnectorTier] = []
    for item in items:
        derived = new_tiered_connector_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_tiered_connector_tier(item: TieredConnectorTier) -> str:
    return tiered_backfill_segment_bucket(item.measured_value())
