"""Seasonal consumer lag entries: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_profile.capped_consumer_lag_checkpoint import (
    CappedConsumerLagCheckpoint,
)
from acme_data.domains.streaming.consumer_lag.lag_profile.strict_consumer_lag_cycle import (
    strict_consumer_lag_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalConsumerLagEntryStatus(StrEnum):
    """Where a seasonal consumer lag entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalConsumerLagEntry:
    """A seasonal consumer lag entry as the consumer lag team keeps it."""

    code: str
    name: str
    column: str
    category: str
    owner_team: str
    quantity: int
    unit: str
    grace_days: int
    capacity: int
    amount: float
    status: SeasonalConsumerLagEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagEntryStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagEntryStatus.OPEN:
                match next_:
                    case SeasonalConsumerLagEntryStatus.RESOLVED:
                        return True
                return False
            case SeasonalConsumerLagEntryStatus.IN_REVIEW:
                match next_:
                    case SeasonalConsumerLagEntryStatus.RESOLVED | SeasonalConsumerLagEntryStatus.ARCHIVED:
                        return True
                return False
            case SeasonalConsumerLagEntryStatus.RESOLVED:
                match next_:
                    case SeasonalConsumerLagEntryStatus.ARCHIVED:
                        return True
                return False
            case SeasonalConsumerLagEntryStatus.REOPENED:
                return next_ == SeasonalConsumerLagEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalConsumerLagEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(float(self.capacity) * self.amount, 2)

    def copy(self) -> SeasonalConsumerLagEntry:
        return SeasonalConsumerLagEntry(
            code=self.code,
            name=self.name,
            column=self.column,
            category=self.category,
            owner_team=self.owner_team,
            quantity=self.quantity,
            unit=self.unit,
            grace_days=self.grace_days,
            capacity=self.capacity,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_consumer_lag_entry(code: str, name: str) -> SeasonalConsumerLagEntry:
    """Starts a seasonal consumer lag entry in status open."""
    return SeasonalConsumerLagEntry(
        code=code,
        name=name,
        column="",
        category="",
        owner_team="",
        quantity=0,
        unit="",
        grace_days=0,
        capacity=0,
        amount=0.0,
        status=SeasonalConsumerLagEntryStatus.OPEN,
    )


class SeasonalConsumerLagEntryRule(Protocol):
    """A rule a seasonal consumer lag entry must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]: ...


@dataclass
class SeasonalConsumerLagEntryRequiredCodeRule:
    message: str

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagEntryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConsumerLagEntryColumnLengthRule:
    max_length: int

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsumerLagEntryRequiredColumnRule:
    message: str

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsumerLagEntryCapacityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalConsumerLagEntryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalConsumerLagEntry) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConsumerLagEntryValidator:
    """Runs every rule of a seasonal consumer lag entry."""

    rules: list[SeasonalConsumerLagEntryRule]

    def validate(self, item: SeasonalConsumerLagEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalConsumerLagEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsumerLagEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consumer_lag_entry_validator() -> SeasonalConsumerLagEntryValidator:
    return SeasonalConsumerLagEntryValidator(
        rules=[SeasonalConsumerLagEntryRequiredCodeRule(message="seasonal consumer lag entry needs a value"), SeasonalConsumerLagEntryGraceDaysRangeRule(min=64, max=120), SeasonalConsumerLagEntryColumnLengthRule(max_length=86400), SeasonalConsumerLagEntryRequiredColumnRule(message="seasonal consumer lag entry needs an entry"), SeasonalConsumerLagEntryCapacityRangeRule(min=64, max=64), SeasonalConsumerLagEntryQuantityRangeRule(min=80, max=255)],
    )


class SeasonalConsumerLagEntryStore(Protocol):
    """Keeps seasonal consumer lag entries by code."""

    def find(self, code: str) -> SeasonalConsumerLagEntry | None: ...

    def save(self, item: SeasonalConsumerLagEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagEntry]: ...


@dataclass
class MemorySeasonalConsumerLagEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagEntry]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagEntry) -> None:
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

    def list(self) -> list[SeasonalConsumerLagEntry]:
        out: list[SeasonalConsumerLagEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_entry_store() -> SeasonalConsumerLagEntryStore:
    return MemorySeasonalConsumerLagEntryStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagEntryStore
    entries: dict[str, SeasonalConsumerLagEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagEntry]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_entry_store(
    inner: MemorySeasonalConsumerLagEntryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagEntryStore:
    return CachedSeasonalConsumerLagEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagEntryQuery:
    """Selects seasonal consumer lag entries. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagEntry) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagEntry]) -> list[SeasonalConsumerLagEntry]:
        matched: list[SeasonalConsumerLagEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_entries(
    store: SeasonalConsumerLagEntryStore,
    query: SeasonalConsumerLagEntryQuery,
) -> list[SeasonalConsumerLagEntry]:
    return query.apply(store.list())


class SeasonalConsumerLagEntryStep(Protocol):
    """One step of the seasonal consumer lag entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsumerLagEntry, value: float) -> float: ...


@dataclass
class FlaggedSeasonalConsumerLagEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsumerLagEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSeasonalConsumerLagEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsumerLagEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSeasonalConsumerLagEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConsumerLagEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalConsumerLagEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalConsumerLagEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalConsumerLagEntryEngine:
    """Runs the seasonal consumer lag entry steps in order and keeps a trace of each."""

    steps: list[SeasonalConsumerLagEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalConsumerLagEntry) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsumerLagEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_consumer_lag_entry_engine(flags: Registry) -> SeasonalConsumerLagEntryEngine:
    return SeasonalConsumerLagEntryEngine(
        steps=[FlaggedSeasonalConsumerLagEntryAdjuster(flags=flags, flag="seasonal-consumer-lag-entry-manual", percent=-4.9), PercentSeasonalConsumerLagEntryAdjuster(percent=16.6), TieredSeasonalConsumerLagEntryAdjuster(bounds=[816.0, 3861.0, 9897.0], rates=[1.09, 0.86, 1.14]), RoundingSeasonalConsumerLagEntryAdjuster(step=0.05)],
        trace=[],
        floor=0.0,
        ceiling=90033.5,
    )


@dataclass
class SeasonalConsumerLagEntryView:
    """How screens and exports show a seasonal consumer lag entry."""

    code: str
    name_text: str
    column_text: str
    category: str
    owner_team: str
    quantity: str
    unit: str
    grace_days: str
    capacity: str
    amount: str
    status_label: str


def to_seasonal_consumer_lag_entry_view(item: SeasonalConsumerLagEntry) -> SeasonalConsumerLagEntryView:
    return SeasonalConsumerLagEntryView(
        code=truncate(item.code, 40),
        name_text=item.name,
        column_text=item.column,
        category=truncate(item.category, 120),
        owner_team=truncate(item.owner_team, 64),
        quantity=str(item.quantity),
        unit=truncate(item.unit, 80),
        grace_days=str(item.grace_days),
        capacity=str(item.capacity),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consumer_lag_entry_views(
    items: list[SeasonalConsumerLagEntry],
) -> list[SeasonalConsumerLagEntryView]:
    views: list[SeasonalConsumerLagEntryView] = []
    for item in items:
        views.append(to_seasonal_consumer_lag_entry_view(item))
    return views


def sum_seasonal_consumer_lag_entry_view(view: SeasonalConsumerLagEntryView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days)
    parsed_capacity = int(view.capacity)
    return float(parsed_quantity) + float(parsed_grace_days) + float(parsed_capacity)


@dataclass
class SeasonalConsumerLagEntryReport:
    """Totals of seasonal consumer lag entries by category."""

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


def build_seasonal_consumer_lag_entry_report(
    title: str,
    items: list[SeasonalConsumerLagEntry],
    clock: Clock,
) -> SeasonalConsumerLagEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalConsumerLagEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_consumer_lag_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_consumer_lag_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77817.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77817.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_consumer_lag_checkpoints_for_entry(
    items: list[CappedConsumerLagCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_seasonal_consumer_lag_entries_from_checkpoint(
    items: list[CappedConsumerLagCheckpoint],
) -> list[SeasonalConsumerLagEntry]:
    out: list[SeasonalConsumerLagEntry] = []
    for item in items:
        derived = new_seasonal_consumer_lag_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_seasonal_consumer_lag_entry(item: SeasonalConsumerLagEntry) -> float:
    return strict_consumer_lag_cycle_weight(1, True)
