"""Primary mapping adjustments: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.assignment.rolling_mapping_assignment import RollingMappingAssignment
from acme_data.domains.ingestion.mapping.assignment.strict_mapping_rollup import classify_strict_mapping_rollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryMappingAdjustmentStatus(StrEnum):
    """Where a primary mapping adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryMappingAdjustment:
    """The record of a primary mapping adjustment and its current status."""

    code: str
    title: str
    margin: float
    accuracy: float
    retries: int
    name: str
    discount: float
    threshold: float
    null_ratio: float
    revision: int
    status: PrimaryMappingAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMappingAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMappingAdjustmentStatus) -> bool:
        match self.status:
            case PrimaryMappingAdjustmentStatus.IDLE:
                match next_:
                    case PrimaryMappingAdjustmentStatus.WARMING | PrimaryMappingAdjustmentStatus.STOPPED:
                        return True
                return False
            case PrimaryMappingAdjustmentStatus.WARMING:
                return next_ == PrimaryMappingAdjustmentStatus.READY
            case PrimaryMappingAdjustmentStatus.READY:
                match next_:
                    case PrimaryMappingAdjustmentStatus.STOPPED:
                        return True
                return False
            case PrimaryMappingAdjustmentStatus.DRAINING:
                match next_:
                    case PrimaryMappingAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMappingAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary mapping adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.threshold * self.null_ratio, 2)

    def copy(self) -> PrimaryMappingAdjustment:
        return PrimaryMappingAdjustment(
            code=self.code,
            title=self.title,
            margin=self.margin,
            accuracy=self.accuracy,
            retries=self.retries,
            name=self.name,
            discount=self.discount,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_mapping_adjustment(code: str, title: str) -> PrimaryMappingAdjustment:
    """Starts a primary mapping adjustment in status idle."""
    return PrimaryMappingAdjustment(
        code=code,
        title=title,
        margin=0.0,
        accuracy=0.0,
        retries=0,
        name="",
        discount=0.0,
        threshold=0.0,
        null_ratio=0.0,
        revision=0,
        status=PrimaryMappingAdjustmentStatus.IDLE,
    )


class PrimaryMappingAdjustmentStore(Protocol):
    """Keeps primary mapping adjustments by code."""

    def find(self, code: str) -> PrimaryMappingAdjustment | None: ...

    def save(self, item: PrimaryMappingAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMappingAdjustment]: ...


@dataclass
class MemoryPrimaryMappingAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMappingAdjustment]
    order: list[str]

    def find(self, code: str) -> PrimaryMappingAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMappingAdjustment) -> None:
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

    def list(self) -> list[PrimaryMappingAdjustment]:
        out: list[PrimaryMappingAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_mapping_adjustment_store() -> PrimaryMappingAdjustmentStore:
    return MemoryPrimaryMappingAdjustmentStore(items={}, order=[])


@dataclass
class CachedPrimaryMappingAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMappingAdjustmentStore
    entries: dict[str, PrimaryMappingAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMappingAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMappingAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMappingAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMappingAdjustment]:
        return self.inner.list()


def new_cached_primary_mapping_adjustment_store(
    inner: MemoryPrimaryMappingAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMappingAdjustmentStore:
    return CachedPrimaryMappingAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMappingAdjustmentQuery:
    """Selects primary mapping adjustments. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMappingAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMappingAdjustment]) -> list[PrimaryMappingAdjustment]:
        matched: list[PrimaryMappingAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_mapping_adjustments(
    store: PrimaryMappingAdjustmentStore,
    query: PrimaryMappingAdjustmentQuery,
) -> list[PrimaryMappingAdjustment]:
    return query.apply(store.list())


class PrimaryMappingAdjustmentModifier(Protocol):
    """One step of the primary mapping adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float: ...


@dataclass
class CapPrimaryMappingAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryMappingAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryMappingAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryMappingAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryMappingAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryMappingAdjustmentAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: PrimaryMappingAdjustment, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PrimaryMappingAdjustmentEngine:
    """Runs the primary mapping adjustment steps in order and keeps a trace of each."""

    steps: list[PrimaryMappingAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryMappingAdjustment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryMappingAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_mapping_adjustment_engine(flags: Registry) -> PrimaryMappingAdjustmentEngine:
    return PrimaryMappingAdjustmentEngine(
        steps=[CapPrimaryMappingAdjustmentAdjuster(cap=31302.0), TieredPrimaryMappingAdjustmentAdjuster(bounds=[972.0, 4075.0, 6357.0], rates=[1.11, 0.92, 0.93]), PercentPrimaryMappingAdjustmentAdjuster(percent=-2.4), FlaggedPrimaryMappingAdjustmentAdjuster(flags=flags, flag="primary-mapping-adjustment-lenient", percent=-6.1), RoundingPrimaryMappingAdjustmentAdjuster(step=0.05), PrimaryMappingAdjustmentAccuracyOffsetAdjuster(weight=1.03)],
        trace=[],
        floor=4.5,
        ceiling=54601.5,
    )


@dataclass
class PrimaryMappingAdjustmentView:
    """How screens and exports show a primary mapping adjustment."""

    code: str
    title: str
    margin: str
    accuracy: str
    retries: str
    name: str
    discount: str
    threshold_text: str
    null_ratio: str
    revision: str
    status_label: str


def to_primary_mapping_adjustment_view(item: PrimaryMappingAdjustment) -> PrimaryMappingAdjustmentView:
    return PrimaryMappingAdjustmentView(
        code=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        retries=str(item.retries),
        name=item.name,
        discount=format(item.discount, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_primary_mapping_adjustment_views(
    items: list[PrimaryMappingAdjustment],
) -> list[PrimaryMappingAdjustmentView]:
    views: list[PrimaryMappingAdjustmentView] = []
    for item in items:
        views.append(to_primary_mapping_adjustment_view(item))
    return views


def sum_primary_mapping_adjustment_view(view: PrimaryMappingAdjustmentView) -> float:
    parsed_margin = float(view.margin)
    parsed_accuracy = float(view.accuracy)
    parsed_retries = int(view.retries)
    return parsed_margin + parsed_accuracy + float(parsed_retries)


@dataclass
class PrimaryMappingAdjustmentReport:
    """Totals of primary mapping adjustments by title."""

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


def build_primary_mapping_adjustment_report(
    title: str,
    items: list[PrimaryMappingAdjustment],
    clock: Clock,
) -> PrimaryMappingAdjustmentReport:
    groups: dict[str, list[PrimaryMappingAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryMappingAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return PrimaryMappingAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_mapping_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63418.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63418.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_mapping_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_mapping_adjustment_code(code: str) -> str:
    """Puts a primary mapping adjustment code in its canonical PMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMA-"):
        return clean
    return f"PMA-{clean.replace(' ', '-')}"


def summarize_rolling_mapping_assignments_for_adjustment(items: list[RollingMappingAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_mapping_adjustments_from_assignment(
    items: list[RollingMappingAssignment],
) -> list[PrimaryMappingAdjustment]:
    out: list[PrimaryMappingAdjustment] = []
    for item in items:
        derived = new_primary_mapping_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_primary_mapping_adjustment(item: PrimaryMappingAdjustment) -> str:
    return classify_strict_mapping_rollup(item.net_exposure())
