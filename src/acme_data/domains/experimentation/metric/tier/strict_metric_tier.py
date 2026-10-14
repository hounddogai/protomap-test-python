"""Strict metric tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictMetricTierStatus(StrEnum):
    """Where a strict metric tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictMetricTier:
    """The record of a strict metric tier and its current status."""

    code: str
    label: str
    capacity: int
    pinned: bool
    notes: str
    sample_rate: float
    discount: float
    ends_at: int
    active: bool
    window_days: int
    status: StrictMetricTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricTierStatus) -> bool:
        match self.status:
            case StrictMetricTierStatus.OPEN:
                match next_:
                    case StrictMetricTierStatus.RESOLVED | StrictMetricTierStatus.ARCHIVED:
                        return True
                return False
            case StrictMetricTierStatus.IN_REVIEW:
                return next_ == StrictMetricTierStatus.REOPENED or next_ == StrictMetricTierStatus.ARCHIVED
            case StrictMetricTierStatus.RESOLVED:
                match next_:
                    case StrictMetricTierStatus.ARCHIVED:
                        return True
                return False
            case StrictMetricTierStatus.REOPENED:
                return next_ == StrictMetricTierStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictMetricTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.ends_at) - self.discount, 2)

    def copy(self) -> StrictMetricTier:
        return StrictMetricTier(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            pinned=self.pinned,
            notes=self.notes,
            sample_rate=self.sample_rate,
            discount=self.discount,
            ends_at=self.ends_at,
            active=self.active,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_metric_tier(code: str, label: str) -> StrictMetricTier:
    """Starts a strict metric tier in status open."""
    return StrictMetricTier(
        code=code,
        label=label,
        capacity=0,
        pinned=False,
        notes="",
        sample_rate=0.0,
        discount=0.0,
        ends_at=0,
        active=False,
        window_days=0,
        status=StrictMetricTierStatus.OPEN,
    )


class StrictMetricTierRule(Protocol):
    """A rule a strict metric tier must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricTier) -> list[str]: ...


@dataclass
class StrictMetricTierRequiredLabelRule:
    message: str

    def check(self, item: StrictMetricTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMetricTierCodePrefixRule:
    prefix: str

    def check(self, item: StrictMetricTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMetricTierSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictMetricTier) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMetricTierValidator:
    """Runs every rule of a strict metric tier."""

    rules: list[StrictMetricTierRule]

    def validate(self, item: StrictMetricTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMetricTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_tier_validator() -> StrictMetricTierValidator:
    return StrictMetricTierValidator(
        rules=[StrictMetricTierRequiredLabelRule(message="strict metric tier needs an entry"), StrictMetricTierCodePrefixRule(prefix="REF"), StrictMetricTierSampleRateRangeRule(min=9.9, max=1271.5)],
    )


class StrictMetricTierStore(Protocol):
    """Keeps strict metric tiers by code."""

    def find(self, code: str) -> StrictMetricTier | None: ...

    def save(self, item: StrictMetricTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricTier]: ...


@dataclass
class MemoryStrictMetricTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricTier]
    order: list[str]

    def find(self, code: str) -> StrictMetricTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricTier) -> None:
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

    def list(self) -> list[StrictMetricTier]:
        out: list[StrictMetricTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_tier_store() -> StrictMetricTierStore:
    return MemoryStrictMetricTierStore(items={}, order=[])


@dataclass
class CachedStrictMetricTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricTierStore
    entries: dict[str, StrictMetricTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricTier]:
        return self.inner.list()


def new_cached_strict_metric_tier_store(
    inner: MemoryStrictMetricTierStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricTierStore:
    return CachedStrictMetricTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictMetricTierQuery:
    """Selects strict metric tiers. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricTier]) -> list[StrictMetricTier]:
        matched: list[StrictMetricTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_tiers(store: StrictMetricTierStore, query: StrictMetricTierQuery) -> list[StrictMetricTier]:
    return query.apply(store.list())


class StrictMetricTierStep(Protocol):
    """One step of the strict metric tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMetricTier, value: float) -> float: ...


@dataclass
class StrictMetricTierEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: StrictMetricTier, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumStrictMetricTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictMetricTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelStrictMetricTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictMetricTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictMetricTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMetricTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictMetricTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMetricTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictMetricTierEngine:
    """Runs the strict metric tier steps in order and keeps a trace of each."""

    steps: list[StrictMetricTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictMetricTier) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictMetricTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_metric_tier_engine() -> StrictMetricTierEngine:
    return StrictMetricTierEngine(
        steps=[StrictMetricTierEndsAtOffsetAdjuster(weight=0.63), MinimumStrictMetricTierAdjuster(minimum=18.2), LabelStrictMetricTierAdjuster(factors={"online": 1.3, "retail": 1.06}), PercentStrictMetricTierAdjuster(percent=-4.8), TieredStrictMetricTierAdjuster(bounds=[6152.0, 6342.0], rates=[0.96, 0.85])],
        trace=[],
        floor=0.5,
        ceiling=47034.1,
    )


@dataclass
class StrictMetricTierView:
    """How screens and exports show a strict metric tier."""

    code: str
    label: str
    capacity_text: str
    pinned_text: str
    notes: str
    sample_rate: str
    discount: str
    ends_at_text: str
    active: str
    window_days: str
    status_label: str


def to_strict_metric_tier_view(item: StrictMetricTier) -> StrictMetricTierView:
    return StrictMetricTierView(
        code=truncate(item.code, 120),
        label=item.label,
        capacity_text=str(item.capacity),
        pinned_text=f"{item.pinned}",
        notes=truncate(item.notes, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        discount=format(item.discount, ".2f"),
        ends_at_text=str(item.ends_at),
        active=f"{item.active}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_strict_metric_tier_views(items: list[StrictMetricTier]) -> list[StrictMetricTierView]:
    views: list[StrictMetricTierView] = []
    for item in items:
        views.append(to_strict_metric_tier_view(item))
    return views


def sum_strict_metric_tier_view(view: StrictMetricTierView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_discount = float(view.discount)
    return float(parsed_capacity) + parsed_sample_rate + parsed_discount


@dataclass
class StrictMetricTierReport:
    """Totals of strict metric tiers by label."""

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


def build_strict_metric_tier_report(
    title: str,
    items: list[StrictMetricTier],
    clock: Clock,
) -> StrictMetricTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return StrictMetricTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_metric_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_metric_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5423.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5423.0:
            break
        spent += amount
        accepted += 1
    return accepted
