"""Steward variances: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.snapshot.steward_ledger import classify_steward_ledger
from acme_data.domains.catalogops.steward.snapshot.steward_snapshot import StewardSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardVarianceStatus(StrEnum):
    """Where a steward variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StewardVariance:
    """A steward variance as the steward team keeps it."""

    code: str
    label: str
    budget: float
    owner_id: str
    created_at: int
    status: StewardVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StewardVarianceStatus) -> bool:
        match self.status:
            case StewardVarianceStatus.OPEN:
                match next_:
                    case StewardVarianceStatus.ARCHIVED:
                        return True
                return False
            case StewardVarianceStatus.IN_REVIEW:
                match next_:
                    case StewardVarianceStatus.RESOLVED:
                        return True
                return False
            case StewardVarianceStatus.RESOLVED:
                return next_ == StewardVarianceStatus.REOPENED
            case StewardVarianceStatus.REOPENED:
                return next_ == StewardVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: StewardVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(self.budget - float(self.created_at), 2)

    def copy(self) -> StewardVariance:
        return StewardVariance(
            code=self.code,
            label=self.label,
            budget=self.budget,
            owner_id=self.owner_id,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_variance(code: str, label: str) -> StewardVariance:
    """Starts a steward variance in status open."""
    return StewardVariance(
        code=code,
        label=label,
        budget=0.0,
        owner_id="",
        created_at=0,
        status=StewardVarianceStatus.OPEN,
    )


class StewardVarianceStore(Protocol):
    """Keeps steward variances by code."""

    def find(self, code: str) -> StewardVariance | None: ...

    def save(self, item: StewardVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardVariance]: ...


@dataclass
class MemoryStewardVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardVariance]
    order: list[str]

    def find(self, code: str) -> StewardVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardVariance) -> None:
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

    def list(self) -> list[StewardVariance]:
        out: list[StewardVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_variance_store() -> StewardVarianceStore:
    return MemoryStewardVarianceStore(items={}, order=[])


@dataclass
class CachedStewardVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardVarianceStore
    entries: dict[str, StewardVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardVariance]:
        return self.inner.list()


def new_cached_steward_variance_store(
    inner: MemoryStewardVarianceStore,
    ttl: int,
    clock: Clock,
) -> StewardVarianceStore:
    return CachedStewardVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardVarianceQuery:
    """Selects steward variances. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardVariance]) -> list[StewardVariance]:
        matched: list[StewardVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_variances(store: StewardVarianceStore, query: StewardVarianceQuery) -> list[StewardVariance]:
    return query.apply(store.list())


class StewardVarianceModifier(Protocol):
    """One step of the steward variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardVariance, value: float) -> float: ...


@dataclass
class FlaggedStewardVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStewardVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStewardVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStewardVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStewardVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StewardVarianceBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: StewardVariance, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class StewardVarianceEngine:
    """Runs the steward variance steps in order and keeps a trace of each."""

    steps: list[StewardVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardVariance) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_variance_engine(flags: Registry) -> StewardVarianceEngine:
    return StewardVarianceEngine(
        steps=[FlaggedStewardVarianceAdjuster(flags=flags, flag="steward-variance-seasonal", percent=4.6), PercentStewardVarianceAdjuster(percent=17.5), CapStewardVarianceAdjuster(cap=29620.0), RoundingStewardVarianceAdjuster(step=0.1), TieredStewardVarianceAdjuster(bounds=[2701.0, 9408.0], rates=[1.01, 0.89]), StewardVarianceBudgetOffsetAdjuster(weight=1.61)],
        trace=[],
        floor=4.5,
        ceiling=55336.2,
    )


@dataclass
class StewardVarianceView:
    """How screens and exports show a steward variance."""

    code: str
    label: str
    budget_text: str
    owner_id_text: str
    created_at: str
    status_label: str


def to_steward_variance_view(item: StewardVariance) -> StewardVarianceView:
    return StewardVarianceView(
        code=item.code,
        label=truncate(item.label, 80),
        budget_text=format(item.budget, ".2f"),
        owner_id_text=truncate(item.owner_id, 40),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_steward_variance_views(items: list[StewardVariance]) -> list[StewardVarianceView]:
    views: list[StewardVarianceView] = []
    for item in items:
        views.append(to_steward_variance_view(item))
    return views


def sum_steward_variance_view(view: StewardVarianceView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_created_at = int(view.created_at)
    return parsed_budget + float(parsed_created_at)


@dataclass
class StewardVarianceReport:
    """Totals of steward variances by label."""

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


def build_steward_variance_report(title: str, items: list[StewardVariance], clock: Clock) -> StewardVarianceReport:
    groups: dict[str, list[StewardVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return StewardVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def steward_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def steward_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21863.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21863.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_variance_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_steward_snapshots_for_variance(items: list[StewardSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_steward_variances_from_snapshot(items: list[StewardSnapshot]) -> list[StewardVariance]:
    out: list[StewardVariance] = []
    for item in items:
        derived = new_steward_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_steward_variance(item: StewardVariance) -> str:
    return classify_steward_ledger(item.weighted_value())
