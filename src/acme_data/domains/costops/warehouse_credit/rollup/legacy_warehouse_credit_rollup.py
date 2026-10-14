"""Legacy warehouse credit rollups: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyWarehouseCreditRollupStatus(StrEnum):
    """Where a legacy warehouse credit rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyWarehouseCreditRollup:
    """The record of a legacy warehouse credit rollup and its current status."""

    code: str
    name: str
    unit: str
    ceiling: float
    cost: float
    created_at: int
    threshold: float
    status: LegacyWarehouseCreditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyWarehouseCreditRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyWarehouseCreditRollupStatus) -> bool:
        match self.status:
            case LegacyWarehouseCreditRollupStatus.DRAFT:
                return next_ == LegacyWarehouseCreditRollupStatus.PENDING or next_ == LegacyWarehouseCreditRollupStatus.SUSPENDED
            case LegacyWarehouseCreditRollupStatus.PENDING:
                return next_ == LegacyWarehouseCreditRollupStatus.ACTIVE or next_ == LegacyWarehouseCreditRollupStatus.SUSPENDED
            case LegacyWarehouseCreditRollupStatus.ACTIVE:
                match next_:
                    case LegacyWarehouseCreditRollupStatus.SUSPENDED | LegacyWarehouseCreditRollupStatus.CLOSED:
                        return True
                return False
            case LegacyWarehouseCreditRollupStatus.SUSPENDED:
                return next_ == LegacyWarehouseCreditRollupStatus.CLOSED
        return False

    def move_to(self, next_: LegacyWarehouseCreditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy warehouse credit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(self.threshold - self.ceiling, 2)

    def copy(self) -> LegacyWarehouseCreditRollup:
        return LegacyWarehouseCreditRollup(
            code=self.code,
            name=self.name,
            unit=self.unit,
            ceiling=self.ceiling,
            cost=self.cost,
            created_at=self.created_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_warehouse_credit_rollup(code: str, name: str) -> LegacyWarehouseCreditRollup:
    """Starts a legacy warehouse credit rollup in status draft."""
    return LegacyWarehouseCreditRollup(
        code=code,
        name=name,
        unit="",
        ceiling=0.0,
        cost=0.0,
        created_at=0,
        threshold=0.0,
        status=LegacyWarehouseCreditRollupStatus.DRAFT,
    )


class LegacyWarehouseCreditRollupRule(Protocol):
    """A rule a legacy warehouse credit rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacyWarehouseCreditRollup) -> list[str]: ...


@dataclass
class LegacyWarehouseCreditRollupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LegacyWarehouseCreditRollup) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyWarehouseCreditRollupRequiredNameRule:
    message: str

    def check(self, item: LegacyWarehouseCreditRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyWarehouseCreditRollupNameLengthRule:
    max_length: int

    def check(self, item: LegacyWarehouseCreditRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyWarehouseCreditRollupCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LegacyWarehouseCreditRollup) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyWarehouseCreditRollupValidator:
    """Runs every rule of a legacy warehouse credit rollup."""

    rules: list[LegacyWarehouseCreditRollupRule]

    def validate(self, item: LegacyWarehouseCreditRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyWarehouseCreditRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyWarehouseCreditRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_warehouse_credit_rollup_validator() -> LegacyWarehouseCreditRollupValidator:
    return LegacyWarehouseCreditRollupValidator(
        rules=[LegacyWarehouseCreditRollupThresholdRangeRule(min=2.0, max=1275.3), LegacyWarehouseCreditRollupRequiredNameRule(message="legacy warehouse credit rollup needs an entry"), LegacyWarehouseCreditRollupNameLengthRule(max_length=120), LegacyWarehouseCreditRollupCeilingRangeRule(min=5.6, max=3090.6)],
    )


class LegacyWarehouseCreditRollupStore(Protocol):
    """Keeps legacy warehouse credit rollups by code."""

    def find(self, code: str) -> LegacyWarehouseCreditRollup | None: ...

    def save(self, item: LegacyWarehouseCreditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyWarehouseCreditRollup]: ...


@dataclass
class MemoryLegacyWarehouseCreditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyWarehouseCreditRollup]
    order: list[str]

    def find(self, code: str) -> LegacyWarehouseCreditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyWarehouseCreditRollup) -> None:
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

    def list(self) -> list[LegacyWarehouseCreditRollup]:
        out: list[LegacyWarehouseCreditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_warehouse_credit_rollup_store() -> LegacyWarehouseCreditRollupStore:
    return MemoryLegacyWarehouseCreditRollupStore(items={}, order=[])


@dataclass
class CachedLegacyWarehouseCreditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyWarehouseCreditRollupStore
    entries: dict[str, LegacyWarehouseCreditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyWarehouseCreditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyWarehouseCreditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyWarehouseCreditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyWarehouseCreditRollup]:
        return self.inner.list()


def new_cached_legacy_warehouse_credit_rollup_store(
    inner: MemoryLegacyWarehouseCreditRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyWarehouseCreditRollupStore:
    return CachedLegacyWarehouseCreditRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyWarehouseCreditRollupQuery:
    """Selects legacy warehouse credit rollups. Empty fields match all."""

    unit: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyWarehouseCreditRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyWarehouseCreditRollup]) -> list[LegacyWarehouseCreditRollup]:
        matched: list[LegacyWarehouseCreditRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_warehouse_credit_rollups(
    store: LegacyWarehouseCreditRollupStore,
    query: LegacyWarehouseCreditRollupQuery,
) -> list[LegacyWarehouseCreditRollup]:
    return query.apply(store.list())


class LegacyWarehouseCreditRollupFactor(Protocol):
    """One step of the legacy warehouse credit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyWarehouseCreditRollup, value: float) -> float: ...


@dataclass
class MinimumLegacyWarehouseCreditRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyWarehouseCreditRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitLegacyWarehouseCreditRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyWarehouseCreditRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyWarehouseCreditRollupThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: LegacyWarehouseCreditRollup, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class LegacyWarehouseCreditRollupEngine:
    """Runs the legacy warehouse credit rollup steps in order and keeps a trace of each."""

    steps: list[LegacyWarehouseCreditRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyWarehouseCreditRollup) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyWarehouseCreditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_warehouse_credit_rollup_engine() -> LegacyWarehouseCreditRollupEngine:
    return LegacyWarehouseCreditRollupEngine(
        steps=[MinimumLegacyWarehouseCreditRollupAdjuster(minimum=28.6), UnitLegacyWarehouseCreditRollupAdjuster(factors={"west": 1.3, "south": 1.38}), LegacyWarehouseCreditRollupThresholdOffsetAdjuster(weight=0.24)],
        trace=[],
        floor=0.5,
        ceiling=8260.0,
    )


@dataclass
class LegacyWarehouseCreditRollupView:
    """How screens and exports show a legacy warehouse credit rollup."""

    code: str
    name: str
    unit_text: str
    ceiling: str
    cost: str
    created_at: str
    threshold: str
    status_label: str


def to_legacy_warehouse_credit_rollup_view(item: LegacyWarehouseCreditRollup) -> LegacyWarehouseCreditRollupView:
    return LegacyWarehouseCreditRollupView(
        code=truncate(item.code, 64),
        name=item.name,
        unit_text=item.unit,
        ceiling=format(item.ceiling, ".2f"),
        cost=format(item.cost, ".2f"),
        created_at=str(item.created_at),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_warehouse_credit_rollup_views(
    items: list[LegacyWarehouseCreditRollup],
) -> list[LegacyWarehouseCreditRollupView]:
    views: list[LegacyWarehouseCreditRollupView] = []
    for item in items:
        views.append(to_legacy_warehouse_credit_rollup_view(item))
    return views


def sum_legacy_warehouse_credit_rollup_view(view: LegacyWarehouseCreditRollupView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_cost = float(view.cost)
    parsed_created_at = int(view.created_at)
    return parsed_ceiling + parsed_cost + float(parsed_created_at)


@dataclass
class LegacyWarehouseCreditRollupReport:
    """Totals of legacy warehouse credit rollups by unit."""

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


def build_legacy_warehouse_credit_rollup_report(
    title: str,
    items: list[LegacyWarehouseCreditRollup],
    clock: Clock,
) -> LegacyWarehouseCreditRollupReport:
    groups: dict[str, list[LegacyWarehouseCreditRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyWarehouseCreditRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return LegacyWarehouseCreditRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_warehouse_credit_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_warehouse_credit_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-warehouse-credit-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_warehouse_credit_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3498.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3498.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_warehouse_credit_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
