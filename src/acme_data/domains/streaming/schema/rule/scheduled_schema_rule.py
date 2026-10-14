"""Scheduled schema rules: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.mapping.fallback_partition_plan_variance import (
    fallback_partition_plan_variance_weight,
)
from acme_data.domains.streaming.partition_plan.mapping.partition_plan_preference import PartitionPlanPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSchemaRuleStatus(StrEnum):
    """Where a scheduled schema rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledSchemaRule:
    """One scheduled schema rule, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    archived: bool
    discount: float
    status: ScheduledSchemaRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchemaRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchemaRuleStatus) -> bool:
        match self.status:
            case ScheduledSchemaRuleStatus.PLANNED:
                match next_:
                    case ScheduledSchemaRuleStatus.SCHEDULED | ScheduledSchemaRuleStatus.COMPLETED:
                        return True
                return False
            case ScheduledSchemaRuleStatus.SCHEDULED:
                return next_ == ScheduledSchemaRuleStatus.IN_PROGRESS
            case ScheduledSchemaRuleStatus.IN_PROGRESS:
                return next_ == ScheduledSchemaRuleStatus.COMPLETED or next_ == ScheduledSchemaRuleStatus.CANCELLED
            case ScheduledSchemaRuleStatus.COMPLETED:
                return next_ == ScheduledSchemaRuleStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledSchemaRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schema rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled schema rule'} {self.code}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ScheduledSchemaRule:
        return ScheduledSchemaRule(
            code=self.code,
            label=self.label,
            visible=self.visible,
            archived=self.archived,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_schema_rule(code: str, label: str) -> ScheduledSchemaRule:
    """Starts a scheduled schema rule in status planned."""
    return ScheduledSchemaRule(
        code=code,
        label=label,
        visible=False,
        archived=False,
        discount=0.0,
        status=ScheduledSchemaRuleStatus.PLANNED,
    )


class ScheduledSchemaRuleStore(Protocol):
    """Keeps scheduled schema rules by code."""

    def find(self, code: str) -> ScheduledSchemaRule | None: ...

    def save(self, item: ScheduledSchemaRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchemaRule]: ...


@dataclass
class MemoryScheduledSchemaRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchemaRule]
    order: list[str]

    def find(self, code: str) -> ScheduledSchemaRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchemaRule) -> None:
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

    def list(self) -> list[ScheduledSchemaRule]:
        out: list[ScheduledSchemaRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schema_rule_store() -> ScheduledSchemaRuleStore:
    return MemoryScheduledSchemaRuleStore(items={}, order=[])


@dataclass
class CachedScheduledSchemaRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchemaRuleStore
    entries: dict[str, ScheduledSchemaRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchemaRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchemaRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchemaRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchemaRule]:
        return self.inner.list()


def new_cached_scheduled_schema_rule_store(
    inner: MemoryScheduledSchemaRuleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchemaRuleStore:
    return CachedScheduledSchemaRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchemaRuleQuery:
    """Selects scheduled schema rules. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchemaRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchemaRule]) -> list[ScheduledSchemaRule]:
        matched: list[ScheduledSchemaRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schema_rules(
    store: ScheduledSchemaRuleStore,
    query: ScheduledSchemaRuleQuery,
) -> list[ScheduledSchemaRule]:
    return query.apply(store.list())


class ScheduledSchemaRuleAdjuster(Protocol):
    """One step of the scheduled schema rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchemaRule, value: float) -> float: ...


@dataclass
class PercentScheduledSchemaRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSchemaRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledSchemaRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSchemaRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledSchemaRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSchemaRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledSchemaRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSchemaRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledSchemaRuleEngine:
    """Runs the scheduled schema rule steps in order and keeps a trace of each."""

    steps: list[ScheduledSchemaRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSchemaRule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSchemaRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_schema_rule_engine() -> ScheduledSchemaRuleEngine:
    return ScheduledSchemaRuleEngine(
        steps=[PercentScheduledSchemaRuleAdjuster(percent=-12.0), RoundingScheduledSchemaRuleAdjuster(step=1.0), TieredScheduledSchemaRuleAdjuster(bounds=[5457.0, 5636.0, 5979.0], rates=[0.97, 1.14, 1.2]), MinimumScheduledSchemaRuleAdjuster(minimum=40.9)],
        trace=[],
        floor=2.7,
        ceiling=42099.6,
    )


@dataclass
class ScheduledSchemaRuleReport:
    """Totals of scheduled schema rules by label."""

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


def build_scheduled_schema_rule_report(
    title: str,
    items: list[ScheduledSchemaRule],
    clock: Clock,
) -> ScheduledSchemaRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledSchemaRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_schema_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_schema_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_partition_plan_preferences_for_rule(items: list[PartitionPlanPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_schema_rules_from_preference(
    items: list[PartitionPlanPreference],
) -> list[ScheduledSchemaRule]:
    out: list[ScheduledSchemaRule] = []
    for item in items:
        derived = new_scheduled_schema_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_scheduled_schema_rule(item: ScheduledSchemaRule) -> float:
    return fallback_partition_plan_variance_weight(5, True)
