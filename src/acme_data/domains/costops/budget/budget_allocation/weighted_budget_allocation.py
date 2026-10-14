"""Weighted budget allocations: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedBudgetAllocationStatus(StrEnum):
    """Where a weighted budget allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedBudgetAllocation:
    """A weighted budget allocation. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    ends_at: int
    category: str
    checksum: str
    status: WeightedBudgetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBudgetAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedBudgetAllocationStatus) -> bool:
        match self.status:
            case WeightedBudgetAllocationStatus.REQUESTED:
                return next_ == WeightedBudgetAllocationStatus.REVOKED or next_ == WeightedBudgetAllocationStatus.EXPIRED
            case WeightedBudgetAllocationStatus.GRANTED:
                match next_:
                    case WeightedBudgetAllocationStatus.EXPIRED:
                        return True
                return False
            case WeightedBudgetAllocationStatus.REVOKED:
                match next_:
                    case WeightedBudgetAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedBudgetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted budget allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.retries) + float(self.ends_at), 2)

    def copy(self) -> WeightedBudgetAllocation:
        return WeightedBudgetAllocation(
            code=self.code,
            name=self.name,
            retries=self.retries,
            ends_at=self.ends_at,
            category=self.category,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_budget_allocation(code: str, name: str) -> WeightedBudgetAllocation:
    """Starts a weighted budget allocation in status requested."""
    return WeightedBudgetAllocation(
        code=code,
        name=name,
        retries=0,
        ends_at=0,
        category="",
        checksum="",
        status=WeightedBudgetAllocationStatus.REQUESTED,
    )


class WeightedBudgetAllocationRule(Protocol):
    """A rule a weighted budget allocation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBudgetAllocation) -> list[str]: ...


@dataclass
class WeightedBudgetAllocationAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: WeightedBudgetAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is stale"]
        return []


@dataclass
class WeightedBudgetAllocationRequiredChecksumRule:
    message: str

    def check(self, item: WeightedBudgetAllocation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBudgetAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedBudgetAllocation) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedBudgetAllocationCodeLengthRule:
    max_length: int

    def check(self, item: WeightedBudgetAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBudgetAllocationValidator:
    """Runs every rule of a weighted budget allocation."""

    rules: list[WeightedBudgetAllocationRule]

    def validate(self, item: WeightedBudgetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedBudgetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBudgetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_budget_allocation_validator() -> WeightedBudgetAllocationValidator:
    return WeightedBudgetAllocationValidator(
        rules=[WeightedBudgetAllocationAllowedChecksumRule(allowed=[]), WeightedBudgetAllocationRequiredChecksumRule(message="weighted budget allocation needs an entry"), WeightedBudgetAllocationEndsAtRangeRule(min=120, max=1000), WeightedBudgetAllocationCodeLengthRule(max_length=86400)],
    )


class WeightedBudgetAllocationStore(Protocol):
    """Keeps weighted budget allocations by code."""

    def find(self, code: str) -> WeightedBudgetAllocation | None: ...

    def save(self, item: WeightedBudgetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBudgetAllocation]: ...


@dataclass
class MemoryWeightedBudgetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBudgetAllocation]
    order: list[str]

    def find(self, code: str) -> WeightedBudgetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBudgetAllocation) -> None:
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

    def list(self) -> list[WeightedBudgetAllocation]:
        out: list[WeightedBudgetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_budget_allocation_store() -> WeightedBudgetAllocationStore:
    return MemoryWeightedBudgetAllocationStore(items={}, order=[])


@dataclass
class CachedWeightedBudgetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBudgetAllocationStore
    entries: dict[str, WeightedBudgetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBudgetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBudgetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBudgetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBudgetAllocation]:
        return self.inner.list()


def new_cached_weighted_budget_allocation_store(
    inner: MemoryWeightedBudgetAllocationStore,
    ttl: int,
    clock: Clock,
) -> WeightedBudgetAllocationStore:
    return CachedWeightedBudgetAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBudgetAllocationQuery:
    """Selects weighted budget allocations. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBudgetAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBudgetAllocation]) -> list[WeightedBudgetAllocation]:
        matched: list[WeightedBudgetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_budget_allocations(
    store: WeightedBudgetAllocationStore,
    query: WeightedBudgetAllocationQuery,
) -> list[WeightedBudgetAllocation]:
    return query.apply(store.list())


class WeightedBudgetAllocationModifier(Protocol):
    """One step of the weighted budget allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float: ...


@dataclass
class TieredWeightedBudgetAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedBudgetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedBudgetAllocationEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapWeightedBudgetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedBudgetAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedBudgetAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedBudgetAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedBudgetAllocationEngine:
    """Runs the weighted budget allocation steps in order and keeps a trace of each."""

    steps: list[WeightedBudgetAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedBudgetAllocation) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedBudgetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_budget_allocation_engine(flags: Registry) -> WeightedBudgetAllocationEngine:
    return WeightedBudgetAllocationEngine(
        steps=[TieredWeightedBudgetAllocationAdjuster(bounds=[5005.0, 7804.0, 8207.0, 9151.0], rates=[1.1, 0.95, 0.86, 1.13]), FlaggedWeightedBudgetAllocationAdjuster(flags=flags, flag="weighted-budget-allocation-manual", percent=-3.7), WeightedBudgetAllocationEndsAtOffsetAdjuster(weight=0.17), CapWeightedBudgetAllocationAdjuster(cap=48812.0), PercentWeightedBudgetAllocationAdjuster(percent=7.1), MinimumWeightedBudgetAllocationAdjuster(minimum=35.7)],
        trace=[],
        floor=1.0,
        ceiling=66588.6,
    )


@dataclass
class WeightedBudgetAllocationView:
    """How screens and exports show a weighted budget allocation."""

    code_text: str
    name: str
    retries_text: str
    ends_at_text: str
    category: str
    checksum: str
    status_label: str


def to_weighted_budget_allocation_view(item: WeightedBudgetAllocation) -> WeightedBudgetAllocationView:
    return WeightedBudgetAllocationView(
        code_text=item.code,
        name=item.name,
        retries_text=str(item.retries),
        ends_at_text=str(item.ends_at),
        category=item.category,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_budget_allocation_views(
    items: list[WeightedBudgetAllocation],
) -> list[WeightedBudgetAllocationView]:
    views: list[WeightedBudgetAllocationView] = []
    for item in items:
        views.append(to_weighted_budget_allocation_view(item))
    return views


def sum_weighted_budget_allocation_view(view: WeightedBudgetAllocationView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_retries) + float(parsed_ends_at)


@dataclass
class WeightedBudgetAllocationReport:
    """Totals of weighted budget allocations by category."""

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


def build_weighted_budget_allocation_report(
    title: str,
    items: list[WeightedBudgetAllocation],
    clock: Clock,
) -> WeightedBudgetAllocationReport:
    groups: dict[str, list[WeightedBudgetAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedBudgetAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return WeightedBudgetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_budget_allocation_code(code: str) -> str:
    """Puts a weighted budget allocation code in its canonical WBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WBA-"):
        return clean
    return f"WBA-{clean.replace(' ', '-')}"


def weighted_budget_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
