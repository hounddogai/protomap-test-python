"""Rolling classification groups: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.notice.classification_allocation import (
    normalize_classification_allocation_code,
)
from acme_data.domains.catalogops.classification.notice.default_classification_slot import DefaultClassificationSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingClassificationGroupStatus(StrEnum):
    """Where a rolling classification group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingClassificationGroup:
    """A rolling classification group as the classification team keeps it."""

    code: str
    title: str
    attempts: int
    unit: str
    window_days: int
    currency: str
    status: RollingClassificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationGroupStatus) -> bool:
        match self.status:
            case RollingClassificationGroupStatus.REQUESTED:
                return next_ == RollingClassificationGroupStatus.REVOKED
            case RollingClassificationGroupStatus.GRANTED:
                match next_:
                    case RollingClassificationGroupStatus.EXPIRED:
                        return True
                return False
            case RollingClassificationGroupStatus.REVOKED:
                return next_ == RollingClassificationGroupStatus.EXPIRED
        return False

    def move_to(self, next_: RollingClassificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) * float(self.attempts), 2)

    def copy(self) -> RollingClassificationGroup:
        return RollingClassificationGroup(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            unit=self.unit,
            window_days=self.window_days,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_classification_group(code: str, title: str) -> RollingClassificationGroup:
    """Starts a rolling classification group in status requested."""
    return RollingClassificationGroup(
        code=code,
        title=title,
        attempts=0,
        unit="",
        window_days=0,
        currency="",
        status=RollingClassificationGroupStatus.REQUESTED,
    )


class RollingClassificationGroupRule(Protocol):
    """A rule a rolling classification group must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationGroup) -> list[str]: ...


@dataclass
class RollingClassificationGroupUnitLengthRule:
    max_length: int

    def check(self, item: RollingClassificationGroup) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationGroupAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: RollingClassificationGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is blocked"]
        return []


@dataclass
class RollingClassificationGroupRequiredUnitRule:
    message: str

    def check(self, item: RollingClassificationGroup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationGroupRequiredCurrencyRule:
    message: str

    def check(self, item: RollingClassificationGroup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationGroupCurrencyLengthRule:
    max_length: int

    def check(self, item: RollingClassificationGroup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationGroupValidator:
    """Runs every rule of a rolling classification group."""

    rules: list[RollingClassificationGroupRule]

    def validate(self, item: RollingClassificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingClassificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_group_validator() -> RollingClassificationGroupValidator:
    return RollingClassificationGroupValidator(
        rules=[RollingClassificationGroupUnitLengthRule(max_length=255), RollingClassificationGroupAllowedCurrencyRule(allowed=["lenient", "pending", "weighted"]), RollingClassificationGroupRequiredUnitRule(message="rolling classification group needs an entry"), RollingClassificationGroupRequiredCurrencyRule(message="rolling classification group needs this field"), RollingClassificationGroupCurrencyLengthRule(max_length=32)],
    )


class RollingClassificationGroupStore(Protocol):
    """Keeps rolling classification groups by code."""

    def find(self, code: str) -> RollingClassificationGroup | None: ...

    def save(self, item: RollingClassificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationGroup]: ...


@dataclass
class MemoryRollingClassificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationGroup]
    order: list[str]

    def find(self, code: str) -> RollingClassificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationGroup) -> None:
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

    def list(self) -> list[RollingClassificationGroup]:
        out: list[RollingClassificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_group_store() -> RollingClassificationGroupStore:
    return MemoryRollingClassificationGroupStore(items={}, order=[])


@dataclass
class CachedRollingClassificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationGroupStore
    entries: dict[str, RollingClassificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationGroup]:
        return self.inner.list()


def new_cached_rolling_classification_group_store(
    inner: MemoryRollingClassificationGroupStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationGroupStore:
    return CachedRollingClassificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationGroupQuery:
    """Selects rolling classification groups. Empty fields match all."""

    unit: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationGroup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationGroup]) -> list[RollingClassificationGroup]:
        matched: list[RollingClassificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_groups(
    store: RollingClassificationGroupStore,
    query: RollingClassificationGroupQuery,
) -> list[RollingClassificationGroup]:
    return query.apply(store.list())


class RollingClassificationGroupAdjuster(Protocol):
    """One step of the rolling classification group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationGroup, value: float) -> float: ...


@dataclass
class RoundingRollingClassificationGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingClassificationGroupWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class MinimumRollingClassificationGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingClassificationGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingClassificationGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingClassificationGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingClassificationGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingClassificationGroupEngine:
    """Runs the rolling classification group steps in order and keeps a trace of each."""

    steps: list[RollingClassificationGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingClassificationGroup) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingClassificationGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_classification_group_engine() -> RollingClassificationGroupEngine:
    return RollingClassificationGroupEngine(
        steps=[RoundingRollingClassificationGroupAdjuster(step=5.0), RollingClassificationGroupWindowDaysOffsetAdjuster(weight=0.7), MinimumRollingClassificationGroupAdjuster(minimum=38.1), CapRollingClassificationGroupAdjuster(cap=37256.0), TieredRollingClassificationGroupAdjuster(bounds=[3020.0, 3874.0], rates=[1.03, 0.98]), PercentRollingClassificationGroupAdjuster(percent=-16.1)],
        trace=[],
        floor=3.8,
        ceiling=18162.5,
    )


@dataclass
class RollingClassificationGroupReport:
    """Totals of rolling classification groups by unit."""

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


def build_rolling_classification_group_report(
    title: str,
    items: list[RollingClassificationGroup],
    clock: Clock,
) -> RollingClassificationGroupReport:
    groups: dict[str, list[RollingClassificationGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingClassificationGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RollingClassificationGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_classification_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_classification_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68257.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68257.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_classification_slots_for_group(items: list[DefaultClassificationSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rolling_classification_groups_from_slot(
    items: list[DefaultClassificationSlot],
) -> list[RollingClassificationGroup]:
    out: list[RollingClassificationGroup] = []
    for item in items:
        derived = new_rolling_classification_group(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_rolling_classification_group(item: RollingClassificationGroup) -> str:
    return normalize_classification_allocation_code(item.code)
