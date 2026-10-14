"""Weighted dimension rules: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedDimensionRuleStatus(StrEnum):
    """Where a weighted dimension rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedDimensionRule:
    """A weighted dimension rule as the dimension team keeps it."""

    code: str
    name: str
    partition: str
    bytes_scanned: int
    checksum: str
    status: WeightedDimensionRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionRuleStatus) -> bool:
        match self.status:
            case WeightedDimensionRuleStatus.NEW:
                return next_ == WeightedDimensionRuleStatus.DONE
            case WeightedDimensionRuleStatus.QUEUED:
                match next_:
                    case WeightedDimensionRuleStatus.DONE | WeightedDimensionRuleStatus.FAILED:
                        return True
                return False
            case WeightedDimensionRuleStatus.RUNNING:
                return next_ == WeightedDimensionRuleStatus.DONE
            case WeightedDimensionRuleStatus.DONE:
                match next_:
                    case WeightedDimensionRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDimensionRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> WeightedDimensionRule:
        return WeightedDimensionRule(
            code=self.code,
            name=self.name,
            partition=self.partition,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_dimension_rule(code: str, name: str) -> WeightedDimensionRule:
    """Starts a weighted dimension rule in status new."""
    return WeightedDimensionRule(
        code=code,
        name=name,
        partition="",
        bytes_scanned=0,
        checksum="",
        status=WeightedDimensionRuleStatus.NEW,
    )


class WeightedDimensionRuleStore(Protocol):
    """Keeps weighted dimension rules by code."""

    def find(self, code: str) -> WeightedDimensionRule | None: ...

    def save(self, item: WeightedDimensionRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionRule]: ...


@dataclass
class MemoryWeightedDimensionRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionRule]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionRule) -> None:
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

    def list(self) -> list[WeightedDimensionRule]:
        out: list[WeightedDimensionRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_rule_store() -> WeightedDimensionRuleStore:
    return MemoryWeightedDimensionRuleStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionRuleStore
    entries: dict[str, WeightedDimensionRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionRule]:
        return self.inner.list()


def new_cached_weighted_dimension_rule_store(
    inner: MemoryWeightedDimensionRuleStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionRuleStore:
    return CachedWeightedDimensionRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionRuleQuery:
    """Selects weighted dimension rules. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionRule]) -> list[WeightedDimensionRule]:
        matched: list[WeightedDimensionRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_rules(
    store: WeightedDimensionRuleStore,
    query: WeightedDimensionRuleQuery,
) -> list[WeightedDimensionRule]:
    return query.apply(store.list())


class WeightedDimensionRuleAdjuster(Protocol):
    """One step of the weighted dimension rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDimensionRule, value: float) -> float: ...


@dataclass
class NameWeightedDimensionRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: WeightedDimensionRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedDimensionRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDimensionRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedDimensionRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDimensionRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDimensionRuleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: WeightedDimensionRule, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedWeightedDimensionRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDimensionRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDimensionRuleEngine:
    """Runs the weighted dimension rule steps in order and keeps a trace of each."""

    steps: list[WeightedDimensionRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedDimensionRule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDimensionRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_dimension_rule_engine(flags: Registry) -> WeightedDimensionRuleEngine:
    return WeightedDimensionRuleEngine(
        steps=[NameWeightedDimensionRuleAdjuster(factors={"retail": 1.28}), CapWeightedDimensionRuleAdjuster(cap=45366.0), PercentWeightedDimensionRuleAdjuster(percent=17.4), WeightedDimensionRuleBytesScannedOffsetAdjuster(weight=1.75), FlaggedWeightedDimensionRuleAdjuster(flags=flags, flag="weighted-dimension-rule-tiered", percent=-7.1)],
        trace=[],
        floor=0.8,
        ceiling=60828.3,
    )


@dataclass
class WeightedDimensionRuleView:
    """How screens and exports show a weighted dimension rule."""

    code_text: str
    name: str
    partition_text: str
    bytes_scanned: str
    checksum: str
    status_label: str


def to_weighted_dimension_rule_view(item: WeightedDimensionRule) -> WeightedDimensionRuleView:
    return WeightedDimensionRuleView(
        code_text=item.code,
        name=truncate(item.name, 80),
        partition_text=item.partition,
        bytes_scanned=str(item.bytes_scanned),
        checksum=truncate(item.checksum, 64),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_dimension_rule_views(items: list[WeightedDimensionRule]) -> list[WeightedDimensionRuleView]:
    views: list[WeightedDimensionRuleView] = []
    for item in items:
        views.append(to_weighted_dimension_rule_view(item))
    return views


def sum_weighted_dimension_rule_view(view: WeightedDimensionRuleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class WeightedDimensionRuleReport:
    """Totals of weighted dimension rules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_dimension_rule_report(
    title: str,
    items: list[WeightedDimensionRule],
    clock: Clock,
) -> WeightedDimensionRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDimensionRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_dimension_rule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_dimension_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26765.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26765.0:
            break
        spent += amount
        accepted += 1
    return accepted
