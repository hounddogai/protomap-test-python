"""Scheduled partition plan rollups: the record, its validation rules, stores, calculation, views, reports, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_segment.regional_partition_plan_notice import (
    RegionalPartitionPlanNotice,
    regional_partition_plan_notice_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledPartitionPlanRollupStatus(StrEnum):
    """Where a scheduled partition plan rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledPartitionPlanRollup:
    """The record of a scheduled partition plan rollup and its current status."""

    code: str
    name: str
    owner_id: str
    model_id: str
    window_days: int
    phone: str
    updated_at: int
    cost: float
    status: ScheduledPartitionPlanRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPartitionPlanRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledPartitionPlanRollupStatus) -> bool:
        match self.status:
            case ScheduledPartitionPlanRollupStatus.PROPOSED:
                return next_ == ScheduledPartitionPlanRollupStatus.APPROVED
            case ScheduledPartitionPlanRollupStatus.APPROVED:
                match next_:
                    case ScheduledPartitionPlanRollupStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledPartitionPlanRollupStatus.REJECTED:
                return next_ == ScheduledPartitionPlanRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledPartitionPlanRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled partition plan rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(float(self.window_days) - self.cost, 2)

    def copy(self) -> ScheduledPartitionPlanRollup:
        return ScheduledPartitionPlanRollup(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            model_id=self.model_id,
            window_days=self.window_days,
            phone=self.phone,
            updated_at=self.updated_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_partition_plan_rollup(code: str, name: str) -> ScheduledPartitionPlanRollup:
    """Starts a scheduled partition plan rollup in status proposed."""
    return ScheduledPartitionPlanRollup(
        code=code,
        name=name,
        owner_id="",
        model_id="",
        window_days=0,
        phone="",
        updated_at=0,
        cost=0.0,
        status=ScheduledPartitionPlanRollupStatus.PROPOSED,
    )


class ScheduledPartitionPlanRollupRule(Protocol):
    """A rule a scheduled partition plan rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]: ...


@dataclass
class ScheduledPartitionPlanRollupRequiredCodeRule:
    message: str

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPartitionPlanRollupOwnerIdLengthRule:
    max_length: int

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledPartitionPlanRollupAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is inconsistent"]
        return []


@dataclass
class ScheduledPartitionPlanRollupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledPartitionPlanRollupCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPartitionPlanRollupRequiredOwnerIdRule:
    message: str

    def check(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPartitionPlanRollupValidator:
    """Runs every rule of a scheduled partition plan rollup."""

    rules: list[ScheduledPartitionPlanRollupRule]

    def validate(self, item: ScheduledPartitionPlanRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledPartitionPlanRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledPartitionPlanRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_partition_plan_rollup_validator() -> ScheduledPartitionPlanRollupValidator:
    return ScheduledPartitionPlanRollupValidator(
        rules=[ScheduledPartitionPlanRollupRequiredCodeRule(message="scheduled partition plan rollup needs an entry"), ScheduledPartitionPlanRollupOwnerIdLengthRule(max_length=80), ScheduledPartitionPlanRollupAllowedOwnerIdRule(allowed=["weighted", "weighted", "legacy"]), ScheduledPartitionPlanRollupWindowDaysRangeRule(min=32, max=80), ScheduledPartitionPlanRollupCostRangeRule(min=2.2, max=3492.2), ScheduledPartitionPlanRollupRequiredOwnerIdRule(message="scheduled partition plan rollup needs an entry")],
    )


class ScheduledPartitionPlanRollupStore(Protocol):
    """Keeps scheduled partition plan rollups by code."""

    def find(self, code: str) -> ScheduledPartitionPlanRollup | None: ...

    def save(self, item: ScheduledPartitionPlanRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPartitionPlanRollup]: ...


@dataclass
class MemoryScheduledPartitionPlanRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPartitionPlanRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledPartitionPlanRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPartitionPlanRollup) -> None:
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

    def list(self) -> list[ScheduledPartitionPlanRollup]:
        out: list[ScheduledPartitionPlanRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_partition_plan_rollup_store() -> ScheduledPartitionPlanRollupStore:
    return MemoryScheduledPartitionPlanRollupStore(items={}, order=[])


@dataclass
class CachedScheduledPartitionPlanRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPartitionPlanRollupStore
    entries: dict[str, ScheduledPartitionPlanRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPartitionPlanRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPartitionPlanRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPartitionPlanRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPartitionPlanRollup]:
        return self.inner.list()


def new_cached_scheduled_partition_plan_rollup_store(
    inner: MemoryScheduledPartitionPlanRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPartitionPlanRollupStore:
    return CachedScheduledPartitionPlanRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPartitionPlanRollupQuery:
    """Selects scheduled partition plan rollups. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPartitionPlanRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPartitionPlanRollup]) -> list[ScheduledPartitionPlanRollup]:
        matched: list[ScheduledPartitionPlanRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_partition_plan_rollups(
    store: ScheduledPartitionPlanRollupStore,
    query: ScheduledPartitionPlanRollupQuery,
) -> list[ScheduledPartitionPlanRollup]:
    return query.apply(store.list())


class ScheduledPartitionPlanRollupFactor(Protocol):
    """One step of the scheduled partition plan rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float: ...


@dataclass
class CapScheduledPartitionPlanRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledPartitionPlanRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameScheduledPartitionPlanRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledPartitionPlanRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledPartitionPlanRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledPartitionPlanRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledPartitionPlanRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledPartitionPlanRollupEngine:
    """Runs the scheduled partition plan rollup steps in order and keeps a trace of each."""

    steps: list[ScheduledPartitionPlanRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledPartitionPlanRollup) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduledPartitionPlanRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_partition_plan_rollup_engine() -> ScheduledPartitionPlanRollupEngine:
    return ScheduledPartitionPlanRollupEngine(
        steps=[CapScheduledPartitionPlanRollupAdjuster(cap=41877.0), MinimumScheduledPartitionPlanRollupAdjuster(minimum=2.0), NameScheduledPartitionPlanRollupAdjuster(factors={"retail": 1.22, "east": 0.91}), TieredScheduledPartitionPlanRollupAdjuster(bounds=[1774.0, 4164.0, 8097.0], rates=[1.16, 0.95, 0.94]), PercentScheduledPartitionPlanRollupAdjuster(percent=24.2), RoundingScheduledPartitionPlanRollupAdjuster(step=0.1)],
        trace=[],
        floor=1.8,
        ceiling=97191.1,
    )


@dataclass
class ScheduledPartitionPlanRollupView:
    """How screens and exports show a scheduled partition plan rollup."""

    code: str
    name: str
    owner_id: str
    model_id: str
    window_days: str
    phone: str
    updated_at_text: str
    cost: str
    status_label: str


def to_scheduled_partition_plan_rollup_view(item: ScheduledPartitionPlanRollup) -> ScheduledPartitionPlanRollupView:
    return ScheduledPartitionPlanRollupView(
        code=item.code,
        name=item.name,
        owner_id=item.owner_id,
        model_id=truncate(item.model_id, 40),
        window_days=str(item.window_days),
        phone=truncate(item.phone, 80),
        updated_at_text=str(item.updated_at),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_partition_plan_rollup_views(
    items: list[ScheduledPartitionPlanRollup],
) -> list[ScheduledPartitionPlanRollupView]:
    views: list[ScheduledPartitionPlanRollupView] = []
    for item in items:
        views.append(to_scheduled_partition_plan_rollup_view(item))
    return views


def sum_scheduled_partition_plan_rollup_view(view: ScheduledPartitionPlanRollupView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_updated_at = int(view.updated_at_text)
    parsed_cost = float(view.cost)
    return float(parsed_window_days) + float(parsed_updated_at) + parsed_cost


@dataclass
class ScheduledPartitionPlanRollupReport:
    """Totals of scheduled partition plan rollups by name."""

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


def build_scheduled_partition_plan_rollup_report(
    title: str,
    items: list[ScheduledPartitionPlanRollup],
    clock: Clock,
) -> ScheduledPartitionPlanRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledPartitionPlanRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_partition_plan_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_partition_plan_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_partition_plan_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_scheduled_partition_plan_rollup(score: float) -> str:
    """Names the band a scheduled partition plan rollup score falls in."""
    if score < 61.2:
        return "ok"
    if score < 75.7:
        return "high"
    if score < 86.9:
        return "low"
    return "elevated"


def summarize_regional_partition_plan_notices_for_rollup(
    items: list[RegionalPartitionPlanNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_scheduled_partition_plan_rollups_from_notice(
    items: list[RegionalPartitionPlanNotice],
) -> list[ScheduledPartitionPlanRollup]:
    out: list[ScheduledPartitionPlanRollup] = []
    for item in items:
        derived = new_scheduled_partition_plan_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_scheduled_partition_plan_rollup(item: ScheduledPartitionPlanRollup) -> float:
    return regional_partition_plan_notice_weight(2, True)
