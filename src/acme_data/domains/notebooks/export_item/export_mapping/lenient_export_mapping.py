"""Lenient export mappings: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.budget.default_export_preference import DefaultExportPreference
from acme_data.domains.notebooks.export_item.budget.fallback_export_budget import (
    normalize_fallback_export_budget_code,
)
from acme_data.domains.notebooks.parameter.parameter_adjustment.regional_parameter_score import (
    regional_parameter_score_weight,
)
from acme_data.domains.notebooks.parameter.parameter_adjustment.seasonal_parameter_adjustment import (
    SeasonalParameterAdjustment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientExportMappingStatus(StrEnum):
    """Where a lenient export mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientExportMapping:
    """A lenient export mapping. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    grace_days: int
    ceiling: float
    category: str
    window_days: int
    owner_team: str
    retries: int
    score: float
    watermark: int
    status: LenientExportMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExportMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientExportMappingStatus) -> bool:
        match self.status:
            case LenientExportMappingStatus.IDLE:
                match next_:
                    case LenientExportMappingStatus.DRAINING:
                        return True
                return False
            case LenientExportMappingStatus.WARMING:
                return next_ == LenientExportMappingStatus.READY or next_ == LenientExportMappingStatus.DRAINING
            case LenientExportMappingStatus.READY:
                match next_:
                    case LenientExportMappingStatus.DRAINING | LenientExportMappingStatus.STOPPED:
                        return True
                return False
            case LenientExportMappingStatus.DRAINING:
                match next_:
                    case LenientExportMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExportMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient export mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient export mapping'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) + self.score, 2)

    def copy(self) -> LenientExportMapping:
        return LenientExportMapping(
            code=self.code,
            name=self.name,
            discount=self.discount,
            grace_days=self.grace_days,
            ceiling=self.ceiling,
            category=self.category,
            window_days=self.window_days,
            owner_team=self.owner_team,
            retries=self.retries,
            score=self.score,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_export_mapping(code: str, name: str) -> LenientExportMapping:
    """Starts a lenient export mapping in status idle."""
    return LenientExportMapping(
        code=code,
        name=name,
        discount=0.0,
        grace_days=0,
        ceiling=0.0,
        category="",
        window_days=0,
        owner_team="",
        retries=0,
        score=0.0,
        watermark=0,
        status=LenientExportMappingStatus.IDLE,
    )


class LenientExportMappingStore(Protocol):
    """Keeps lenient export mappings by code."""

    def find(self, code: str) -> LenientExportMapping | None: ...

    def save(self, item: LenientExportMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExportMapping]: ...


@dataclass
class MemoryLenientExportMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExportMapping]
    order: list[str]

    def find(self, code: str) -> LenientExportMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExportMapping) -> None:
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

    def list(self) -> list[LenientExportMapping]:
        out: list[LenientExportMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_export_mapping_store() -> LenientExportMappingStore:
    return MemoryLenientExportMappingStore(items={}, order=[])


@dataclass
class CachedLenientExportMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExportMappingStore
    entries: dict[str, LenientExportMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExportMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExportMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExportMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExportMapping]:
        return self.inner.list()


def new_cached_lenient_export_mapping_store(
    inner: MemoryLenientExportMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientExportMappingStore:
    return CachedLenientExportMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExportMappingQuery:
    """Selects lenient export mappings. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExportMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExportMapping]) -> list[LenientExportMapping]:
        matched: list[LenientExportMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_export_mappings(
    store: LenientExportMappingStore,
    query: LenientExportMappingQuery,
) -> list[LenientExportMapping]:
    return query.apply(store.list())


class LenientExportMappingStep(Protocol):
    """One step of the lenient export mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExportMapping, value: float) -> float: ...


@dataclass
class CapLenientExportMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientExportMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientExportMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientExportMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExportMappingWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: LenientExportMapping, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredLenientExportMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExportMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientExportMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExportMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientExportMappingEngine:
    """Runs the lenient export mapping steps in order and keeps a trace of each."""

    steps: list[LenientExportMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientExportMapping) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExportMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_export_mapping_engine(flags: Registry) -> LenientExportMappingEngine:
    return LenientExportMappingEngine(
        steps=[CapLenientExportMappingAdjuster(cap=36064.0), FlaggedLenientExportMappingAdjuster(flags=flags, flag="lenient-export-mapping-tiered", percent=-5.1), LenientExportMappingWindowDaysOffsetAdjuster(weight=1.24), TieredLenientExportMappingAdjuster(bounds=[487.0, 2270.0, 2777.0], rates=[1.0, 0.95, 0.94]), PercentLenientExportMappingAdjuster(percent=-7.3)],
        trace=[],
        floor=4.7,
        ceiling=30934.4,
    )


@dataclass
class LenientExportMappingView:
    """How screens and exports show a lenient export mapping."""

    code: str
    name: str
    discount: str
    grace_days: str
    ceiling: str
    category: str
    window_days: str
    owner_team: str
    retries: str
    score_text: str
    watermark: str
    status_label: str


def to_lenient_export_mapping_view(item: LenientExportMapping) -> LenientExportMappingView:
    return LenientExportMappingView(
        code=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        ceiling=format(item.ceiling, ".2f"),
        category=item.category,
        window_days=str(item.window_days),
        owner_team=item.owner_team,
        retries=str(item.retries),
        score_text=format(item.score, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_export_mapping_views(items: list[LenientExportMapping]) -> list[LenientExportMappingView]:
    views: list[LenientExportMappingView] = []
    for item in items:
        views.append(to_lenient_export_mapping_view(item))
    return views


def sum_lenient_export_mapping_view(view: LenientExportMappingView) -> float:
    parsed_discount = float(view.discount)
    parsed_grace_days = int(view.grace_days)
    parsed_ceiling = float(view.ceiling)
    return parsed_discount + float(parsed_grace_days) + parsed_ceiling


@dataclass
class LenientExportMappingReport:
    """Totals of lenient export mappings by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_export_mapping_report(
    title: str,
    items: list[LenientExportMapping],
    clock: Clock,
) -> LenientExportMappingReport:
    groups: dict[str, list[LenientExportMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientExportMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LenientExportMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_export_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_lenient_export_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_export_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_default_export_preferences_for_mapping(items: list[DefaultExportPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_lenient_export_mappings_from_preference(
    items: list[DefaultExportPreference],
) -> list[LenientExportMapping]:
    out: list[LenientExportMapping] = []
    for item in items:
        derived = new_lenient_export_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_lenient_export_mapping(item: LenientExportMapping) -> str:
    return normalize_fallback_export_budget_code(item.code)


def summarize_seasonal_parameter_adjustments_for_mapping(
    items: list[SeasonalParameterAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_lenient_export_mappings_from_adjustment(
    items: list[SeasonalParameterAdjustment],
) -> list[LenientExportMapping]:
    out: list[LenientExportMapping] = []
    for item in items:
        derived = new_lenient_export_mapping(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_lenient_export_mapping(item: LenientExportMapping) -> float:
    return regional_parameter_score_weight(1, True)
