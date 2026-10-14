"""Weighted rule set tiers: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedRuleSetTierStatus(StrEnum):
    """Where a weighted rule set tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedRuleSetTier:
    """A weighted rule set tier. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    title: str
    minimum: float
    floor_value: float
    unit: str
    status: WeightedRuleSetTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedRuleSetTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedRuleSetTierStatus) -> bool:
        match self.status:
            case WeightedRuleSetTierStatus.NEW:
                return next_ == WeightedRuleSetTierStatus.QUEUED
            case WeightedRuleSetTierStatus.QUEUED:
                return next_ == WeightedRuleSetTierStatus.RUNNING
            case WeightedRuleSetTierStatus.RUNNING:
                return next_ == WeightedRuleSetTierStatus.DONE
            case WeightedRuleSetTierStatus.DONE:
                match next_:
                    case WeightedRuleSetTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedRuleSetTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted rule set tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.floor_value + self.minimum, 2)

    def copy(self) -> WeightedRuleSetTier:
        return WeightedRuleSetTier(
            code=self.code,
            name=self.name,
            label=self.label,
            title=self.title,
            minimum=self.minimum,
            floor_value=self.floor_value,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_rule_set_tier(code: str, name: str) -> WeightedRuleSetTier:
    """Starts a weighted rule set tier in status new."""
    return WeightedRuleSetTier(
        code=code,
        name=name,
        label="",
        title="",
        minimum=0.0,
        floor_value=0.0,
        unit="",
        status=WeightedRuleSetTierStatus.NEW,
    )


class WeightedRuleSetTierRule(Protocol):
    """A rule a weighted rule set tier must pass. Check returns its problems, or none."""

    def check(self, item: WeightedRuleSetTier) -> list[str]: ...


@dataclass
class WeightedRuleSetTierCodePrefixRule:
    prefix: str

    def check(self, item: WeightedRuleSetTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedRuleSetTierRequiredLabelRule:
    message: str

    def check(self, item: WeightedRuleSetTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetTierFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WeightedRuleSetTier) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class WeightedRuleSetTierRequiredCodeRule:
    message: str

    def check(self, item: WeightedRuleSetTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedRuleSetTierValidator:
    """Runs every rule of a weighted rule set tier."""

    rules: list[WeightedRuleSetTierRule]

    def validate(self, item: WeightedRuleSetTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedRuleSetTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedRuleSetTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_rule_set_tier_validator() -> WeightedRuleSetTierValidator:
    return WeightedRuleSetTierValidator(
        rules=[WeightedRuleSetTierCodePrefixRule(prefix="ACM"), WeightedRuleSetTierRequiredLabelRule(message="weighted rule set tier needs this field"), WeightedRuleSetTierFloorValueRangeRule(min=2.6, max=1236.9), WeightedRuleSetTierRequiredCodeRule(message="weighted rule set tier needs this field")],
    )


class WeightedRuleSetTierStore(Protocol):
    """Keeps weighted rule set tiers by code."""

    def find(self, code: str) -> WeightedRuleSetTier | None: ...

    def save(self, item: WeightedRuleSetTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedRuleSetTier]: ...


@dataclass
class MemoryWeightedRuleSetTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedRuleSetTier]
    order: list[str]

    def find(self, code: str) -> WeightedRuleSetTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedRuleSetTier) -> None:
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

    def list(self) -> list[WeightedRuleSetTier]:
        out: list[WeightedRuleSetTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_rule_set_tier_store() -> WeightedRuleSetTierStore:
    return MemoryWeightedRuleSetTierStore(items={}, order=[])


@dataclass
class CachedWeightedRuleSetTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedRuleSetTierStore
    entries: dict[str, WeightedRuleSetTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedRuleSetTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedRuleSetTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedRuleSetTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedRuleSetTier]:
        return self.inner.list()


def new_cached_weighted_rule_set_tier_store(
    inner: MemoryWeightedRuleSetTierStore,
    ttl: int,
    clock: Clock,
) -> WeightedRuleSetTierStore:
    return CachedWeightedRuleSetTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedRuleSetTierQuery:
    """Selects weighted rule set tiers. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedRuleSetTier) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedRuleSetTier]) -> list[WeightedRuleSetTier]:
        matched: list[WeightedRuleSetTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_rule_set_tiers(
    store: WeightedRuleSetTierStore,
    query: WeightedRuleSetTierQuery,
) -> list[WeightedRuleSetTier]:
    return query.apply(store.list())


class WeightedRuleSetTierModifier(Protocol):
    """One step of the weighted rule set tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float: ...


@dataclass
class FlaggedWeightedRuleSetTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedRuleSetTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitWeightedRuleSetTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedRuleSetTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedRuleSetTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedRuleSetTierMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: WeightedRuleSetTier, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class WeightedRuleSetTierEngine:
    """Runs the weighted rule set tier steps in order and keeps a trace of each."""

    steps: list[WeightedRuleSetTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedRuleSetTier) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedRuleSetTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_rule_set_tier_engine(flags: Registry) -> WeightedRuleSetTierEngine:
    return WeightedRuleSetTierEngine(
        steps=[FlaggedWeightedRuleSetTierAdjuster(flags=flags, flag="weighted-rule-set-tier-default", percent=3.2), TieredWeightedRuleSetTierAdjuster(bounds=[446.0, 5307.0, 6235.0, 7782.0], rates=[1.19, 1.12, 1.19, 1.13]), UnitWeightedRuleSetTierAdjuster(factors={"east": 1.22, "west": 0.78}), CapWeightedRuleSetTierAdjuster(cap=31341.0), MinimumWeightedRuleSetTierAdjuster(minimum=9.9), WeightedRuleSetTierMinimumOffsetAdjuster(weight=1.05)],
        trace=[],
        floor=4.0,
        ceiling=72851.7,
    )


@dataclass
class WeightedRuleSetTierView:
    """How screens and exports show a weighted rule set tier."""

    code: str
    name: str
    label: str
    title_text: str
    minimum_text: str
    floor_value: str
    unit_text: str
    status_label: str


def to_weighted_rule_set_tier_view(item: WeightedRuleSetTier) -> WeightedRuleSetTierView:
    return WeightedRuleSetTierView(
        code=item.code,
        name=item.name,
        label=item.label,
        title_text=item.title,
        minimum_text=format(item.minimum, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_rule_set_tier_views(items: list[WeightedRuleSetTier]) -> list[WeightedRuleSetTierView]:
    views: list[WeightedRuleSetTierView] = []
    for item in items:
        views.append(to_weighted_rule_set_tier_view(item))
    return views


def sum_weighted_rule_set_tier_view(view: WeightedRuleSetTierView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_minimum + parsed_floor_value


@dataclass
class WeightedRuleSetTierReport:
    """Totals of weighted rule set tiers by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_weighted_rule_set_tier_report(
    title: str,
    items: list[WeightedRuleSetTier],
    clock: Clock,
) -> WeightedRuleSetTierReport:
    groups: dict[str, list[WeightedRuleSetTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedRuleSetTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return WeightedRuleSetTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_rule_set_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_rule_set_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
