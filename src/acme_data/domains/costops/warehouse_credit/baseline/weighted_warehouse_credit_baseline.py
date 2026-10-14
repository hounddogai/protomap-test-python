"""Weighted warehouse credit baselines: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedWarehouseCreditBaselineStatus(StrEnum):
    """Where a weighted warehouse credit baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedWarehouseCreditBaseline:
    """A weighted warehouse credit baseline as the warehouse credit team keeps it."""

    code: str
    label: str
    reviewer: str
    active: bool
    maximum: float
    status: WeightedWarehouseCreditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedWarehouseCreditBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedWarehouseCreditBaselineStatus) -> bool:
        match self.status:
            case WeightedWarehouseCreditBaselineStatus.PROPOSED:
                match next_:
                    case WeightedWarehouseCreditBaselineStatus.REJECTED | WeightedWarehouseCreditBaselineStatus.WITHDRAWN:
                        return True
                return False
            case WeightedWarehouseCreditBaselineStatus.APPROVED:
                match next_:
                    case WeightedWarehouseCreditBaselineStatus.REJECTED | WeightedWarehouseCreditBaselineStatus.WITHDRAWN:
                        return True
                return False
            case WeightedWarehouseCreditBaselineStatus.REJECTED:
                match next_:
                    case WeightedWarehouseCreditBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedWarehouseCreditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted warehouse credit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted warehouse credit baseline'} {self.code}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> WeightedWarehouseCreditBaseline:
        return WeightedWarehouseCreditBaseline(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            active=self.active,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_warehouse_credit_baseline(code: str, label: str) -> WeightedWarehouseCreditBaseline:
    """Starts a weighted warehouse credit baseline in status proposed."""
    return WeightedWarehouseCreditBaseline(
        code=code,
        label=label,
        reviewer="",
        active=False,
        maximum=0.0,
        status=WeightedWarehouseCreditBaselineStatus.PROPOSED,
    )


class WeightedWarehouseCreditBaselineStore(Protocol):
    """Keeps weighted warehouse credit baselines by code."""

    def find(self, code: str) -> WeightedWarehouseCreditBaseline | None: ...

    def save(self, item: WeightedWarehouseCreditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedWarehouseCreditBaseline]: ...


@dataclass
class MemoryWeightedWarehouseCreditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedWarehouseCreditBaseline]
    order: list[str]

    def find(self, code: str) -> WeightedWarehouseCreditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedWarehouseCreditBaseline) -> None:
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

    def list(self) -> list[WeightedWarehouseCreditBaseline]:
        out: list[WeightedWarehouseCreditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_warehouse_credit_baseline_store() -> WeightedWarehouseCreditBaselineStore:
    return MemoryWeightedWarehouseCreditBaselineStore(items={}, order=[])


@dataclass
class CachedWeightedWarehouseCreditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedWarehouseCreditBaselineStore
    entries: dict[str, WeightedWarehouseCreditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedWarehouseCreditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedWarehouseCreditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedWarehouseCreditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedWarehouseCreditBaseline]:
        return self.inner.list()


def new_cached_weighted_warehouse_credit_baseline_store(
    inner: MemoryWeightedWarehouseCreditBaselineStore,
    ttl: int,
    clock: Clock,
) -> WeightedWarehouseCreditBaselineStore:
    return CachedWeightedWarehouseCreditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedWarehouseCreditBaselineQuery:
    """Selects weighted warehouse credit baselines. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedWarehouseCreditBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedWarehouseCreditBaseline]) -> list[WeightedWarehouseCreditBaseline]:
        matched: list[WeightedWarehouseCreditBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_warehouse_credit_baselines(
    store: WeightedWarehouseCreditBaselineStore,
    query: WeightedWarehouseCreditBaselineQuery,
) -> list[WeightedWarehouseCreditBaseline]:
    return query.apply(store.list())


class WeightedWarehouseCreditBaselineFactor(Protocol):
    """One step of the weighted warehouse credit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float: ...


@dataclass
class TieredWeightedWarehouseCreditBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedWarehouseCreditBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedWarehouseCreditBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedWarehouseCreditBaselineMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class RoundingWeightedWarehouseCreditBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedWarehouseCreditBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedWarehouseCreditBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedWarehouseCreditBaselineEngine:
    """Runs the weighted warehouse credit baseline steps in order and keeps a trace of each."""

    steps: list[WeightedWarehouseCreditBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedWarehouseCreditBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedWarehouseCreditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_warehouse_credit_baseline_engine(flags: Registry) -> WeightedWarehouseCreditBaselineEngine:
    return WeightedWarehouseCreditBaselineEngine(
        steps=[TieredWeightedWarehouseCreditBaselineAdjuster(bounds=[1071.0, 4322.0, 5670.0, 9270.0], rates=[0.99, 0.87, 1.16, 0.94]), FlaggedWeightedWarehouseCreditBaselineAdjuster(flags=flags, flag="weighted-warehouse-credit-baseline-lenient", percent=-9.8), MinimumWeightedWarehouseCreditBaselineAdjuster(minimum=37.1), WeightedWarehouseCreditBaselineMaximumOffsetAdjuster(weight=1.57), RoundingWeightedWarehouseCreditBaselineAdjuster(step=5.0), PercentWeightedWarehouseCreditBaselineAdjuster(percent=21.2)],
        trace=[],
        floor=4.9,
        ceiling=43808.9,
    )


@dataclass
class WeightedWarehouseCreditBaselineView:
    """How screens and exports show a weighted warehouse credit baseline."""

    code: str
    label: str
    reviewer: str
    active: str
    maximum: str
    status_label: str


def to_weighted_warehouse_credit_baseline_view(
    item: WeightedWarehouseCreditBaseline,
) -> WeightedWarehouseCreditBaselineView:
    return WeightedWarehouseCreditBaselineView(
        code=item.code,
        label=item.label,
        reviewer=item.reviewer,
        active=f"{item.active}",
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_warehouse_credit_baseline_views(
    items: list[WeightedWarehouseCreditBaseline],
) -> list[WeightedWarehouseCreditBaselineView]:
    views: list[WeightedWarehouseCreditBaselineView] = []
    for item in items:
        views.append(to_weighted_warehouse_credit_baseline_view(item))
    return views


def sum_weighted_warehouse_credit_baseline_view(view: WeightedWarehouseCreditBaselineView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class WeightedWarehouseCreditBaselineReport:
    """Totals of weighted warehouse credit baselines by label."""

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


def build_weighted_warehouse_credit_baseline_report(
    title: str,
    items: list[WeightedWarehouseCreditBaseline],
    clock: Clock,
) -> WeightedWarehouseCreditBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedWarehouseCreditBaselineReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def weighted_warehouse_credit_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def weighted_warehouse_credit_baseline_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_weighted_warehouse_credit_baseline(score: float) -> str:
    """Names the band a weighted warehouse credit baseline score falls in."""
    if score < 36.2:
        return "high"
    if score < 57.6:
        return "medium"
    if score < 81.8:
        return "ok"
    return "elevated"
