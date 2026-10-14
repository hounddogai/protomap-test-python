"""Seasonal measure slots: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.segment.primary_measure_segment import primary_measure_segment_weight
from acme_data.domains.semantic.measure.segment.tiered_measure_slot import TieredMeasureSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalMeasureSlotStatus(StrEnum):
    """Where a seasonal measure slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalMeasureSlot:
    """The record of a seasonal measure slot and its current status."""

    code: str
    title: str
    attributes: dict[str, str]
    external_ref: str
    feature_name: str
    ends_at: int
    quantity: int
    freshness_hours: int
    cost: float
    status: SeasonalMeasureSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureSlotStatus) -> bool:
        match self.status:
            case SeasonalMeasureSlotStatus.CREATED:
                match next_:
                    case SeasonalMeasureSlotStatus.RETIRED:
                        return True
                return False
            case SeasonalMeasureSlotStatus.VALIDATED:
                match next_:
                    case SeasonalMeasureSlotStatus.RETIRED:
                        return True
                return False
            case SeasonalMeasureSlotStatus.PUBLISHED:
                match next_:
                    case SeasonalMeasureSlotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMeasureSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal measure slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.quantity), 2)

    def copy(self) -> SeasonalMeasureSlot:
        return SeasonalMeasureSlot(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            external_ref=self.external_ref,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_measure_slot(code: str, title: str) -> SeasonalMeasureSlot:
    """Starts a seasonal measure slot in status created."""
    return SeasonalMeasureSlot(
        code=code,
        title=title,
        attributes={},
        external_ref="",
        feature_name="",
        ends_at=0,
        quantity=0,
        freshness_hours=0,
        cost=0.0,
        status=SeasonalMeasureSlotStatus.CREATED,
    )


class SeasonalMeasureSlotRule(Protocol):
    """A rule a seasonal measure slot must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureSlot) -> list[str]: ...


@dataclass
class SeasonalMeasureSlotCostRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMeasureSlot) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMeasureSlotFeatureNameLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureSlot) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureSlotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMeasureSlot) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMeasureSlotTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureSlotValidator:
    """Runs every rule of a seasonal measure slot."""

    rules: list[SeasonalMeasureSlotRule]

    def validate(self, item: SeasonalMeasureSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalMeasureSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_slot_validator() -> SeasonalMeasureSlotValidator:
    return SeasonalMeasureSlotValidator(
        rules=[SeasonalMeasureSlotCostRangeRule(min=2.3, max=1231.6), SeasonalMeasureSlotFeatureNameLengthRule(max_length=1000), SeasonalMeasureSlotFreshnessHoursRangeRule(min=120, max=1000), SeasonalMeasureSlotTitleLengthRule(max_length=16)],
    )


class SeasonalMeasureSlotStore(Protocol):
    """Keeps seasonal measure slots by code."""

    def find(self, code: str) -> SeasonalMeasureSlot | None: ...

    def save(self, item: SeasonalMeasureSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureSlot]: ...


@dataclass
class MemorySeasonalMeasureSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureSlot]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureSlot) -> None:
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

    def list(self) -> list[SeasonalMeasureSlot]:
        out: list[SeasonalMeasureSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_slot_store() -> SeasonalMeasureSlotStore:
    return MemorySeasonalMeasureSlotStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureSlotStore
    entries: dict[str, SeasonalMeasureSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureSlot]:
        return self.inner.list()


def new_cached_seasonal_measure_slot_store(
    inner: MemorySeasonalMeasureSlotStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureSlotStore:
    return CachedSeasonalMeasureSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureSlotQuery:
    """Selects seasonal measure slots. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureSlot]) -> list[SeasonalMeasureSlot]:
        matched: list[SeasonalMeasureSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_slots(
    store: SeasonalMeasureSlotStore,
    query: SeasonalMeasureSlotQuery,
) -> list[SeasonalMeasureSlot]:
    return query.apply(store.list())


class SeasonalMeasureSlotAdjuster(Protocol):
    """One step of the seasonal measure slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float: ...


@dataclass
class TieredSeasonalMeasureSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalMeasureSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalMeasureSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalMeasureSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleSeasonalMeasureSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSeasonalMeasureSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMeasureSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalMeasureSlotEngine:
    """Runs the seasonal measure slot steps in order and keeps a trace of each."""

    steps: list[SeasonalMeasureSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalMeasureSlot) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[SeasonalMeasureSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_measure_slot_engine(flags: Registry) -> SeasonalMeasureSlotEngine:
    return SeasonalMeasureSlotEngine(
        steps=[TieredSeasonalMeasureSlotAdjuster(bounds=[4912.0, 5455.0], rates=[0.81, 0.92]), MinimumSeasonalMeasureSlotAdjuster(minimum=16.7), PercentSeasonalMeasureSlotAdjuster(percent=15.3), CapSeasonalMeasureSlotAdjuster(cap=40042.0), TitleSeasonalMeasureSlotAdjuster(factors={"west": 1.03, "south": 1.38}), FlaggedSeasonalMeasureSlotAdjuster(flags=flags, flag="seasonal-measure-slot-manual", percent=1.8)],
        trace=[],
        floor=2.1,
        ceiling=85122.8,
    )


@dataclass
class SeasonalMeasureSlotView:
    """How screens and exports show a seasonal measure slot."""

    code: str
    title: str
    external_ref: str
    feature_name: str
    ends_at_text: str
    quantity: str
    freshness_hours_text: str
    cost_text: str
    status_label: str


def to_seasonal_measure_slot_view(item: SeasonalMeasureSlot) -> SeasonalMeasureSlotView:
    return SeasonalMeasureSlotView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        external_ref=item.external_ref,
        feature_name=truncate(item.feature_name, 120),
        ends_at_text=str(item.ends_at),
        quantity=str(item.quantity),
        freshness_hours_text=str(item.freshness_hours),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_measure_slot_views(items: list[SeasonalMeasureSlot]) -> list[SeasonalMeasureSlotView]:
    views: list[SeasonalMeasureSlotView] = []
    for item in items:
        views.append(to_seasonal_measure_slot_view(item))
    return views


def sum_seasonal_measure_slot_view(view: SeasonalMeasureSlotView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_ends_at) + float(parsed_quantity) + float(parsed_freshness_hours)


@dataclass
class SeasonalMeasureSlotReport:
    """Totals of seasonal measure slots by title."""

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


def build_seasonal_measure_slot_report(
    title: str,
    items: list[SeasonalMeasureSlot],
    clock: Clock,
) -> SeasonalMeasureSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalMeasureSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_measure_slot(score: float) -> str:
    """Names the band a seasonal measure slot score falls in."""
    if score < 3.9:
        return "minimal"
    if score < 8.4:
        return "low"
    if score < 49.7:
        return "critical"
    return "medium"


def seasonal_measure_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_measure_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def seasonal_measure_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_tiered_measure_slots_for_slot(items: list[TieredMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_measure_slots_from_slot(items: list[TieredMeasureSlot]) -> list[SeasonalMeasureSlot]:
    out: list[SeasonalMeasureSlot] = []
    for item in items:
        derived = new_seasonal_measure_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_seasonal_measure_slot(item: SeasonalMeasureSlot) -> float:
    return primary_measure_segment_weight(2, True)
