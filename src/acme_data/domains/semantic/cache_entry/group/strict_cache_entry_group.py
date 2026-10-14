"""Strict cache entry groups: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import (
    DimensionSlot,
    normalize_dimension_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCacheEntryGroupStatus(StrEnum):
    """Where a strict cache entry group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictCacheEntryGroup:
    """A strict cache entry group. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    category: str
    partition: str
    duration_minutes: int
    amount: float
    summary: str
    status: StrictCacheEntryGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryGroupStatus) -> bool:
        match self.status:
            case StrictCacheEntryGroupStatus.OPEN:
                match next_:
                    case StrictCacheEntryGroupStatus.RESOLVED:
                        return True
                return False
            case StrictCacheEntryGroupStatus.IN_REVIEW:
                match next_:
                    case StrictCacheEntryGroupStatus.RESOLVED | StrictCacheEntryGroupStatus.REOPENED:
                        return True
                return False
            case StrictCacheEntryGroupStatus.RESOLVED:
                return next_ == StrictCacheEntryGroupStatus.REOPENED or next_ == StrictCacheEntryGroupStatus.ARCHIVED
            case StrictCacheEntryGroupStatus.REOPENED:
                return next_ == StrictCacheEntryGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictCacheEntryGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'strict cache entry group'} {self.code}"

    def projected_load(self) -> float:
        return round(self.amount - float(self.duration_minutes), 2)

    def copy(self) -> StrictCacheEntryGroup:
        return StrictCacheEntryGroup(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            category=self.category,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_cache_entry_group(code: str, label: str) -> StrictCacheEntryGroup:
    """Starts a strict cache entry group in status open."""
    return StrictCacheEntryGroup(
        code=code,
        label=label,
        starts_at=0,
        category="",
        partition="",
        duration_minutes=0,
        amount=0.0,
        summary="",
        status=StrictCacheEntryGroupStatus.OPEN,
    )


class StrictCacheEntryGroupRule(Protocol):
    """A rule a strict cache entry group must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryGroup) -> list[str]: ...


@dataclass
class StrictCacheEntryGroupRequiredLabelRule:
    message: str

    def check(self, item: StrictCacheEntryGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryGroupDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryGroup) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryGroupAmountRangeRule:
    min: float
    max: float

    def check(self, item: StrictCacheEntryGroup) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictCacheEntryGroupCodePrefixRule:
    prefix: str

    def check(self, item: StrictCacheEntryGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictCacheEntryGroupValidator:
    """Runs every rule of a strict cache entry group."""

    rules: list[StrictCacheEntryGroupRule]

    def validate(self, item: StrictCacheEntryGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCacheEntryGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_group_validator() -> StrictCacheEntryGroupValidator:
    return StrictCacheEntryGroupValidator(
        rules=[StrictCacheEntryGroupRequiredLabelRule(message="strict cache entry group needs this field"), StrictCacheEntryGroupDurationMinutesRangeRule(min=32, max=80), StrictCacheEntryGroupAmountRangeRule(min=1.1, max=4595.3), StrictCacheEntryGroupCodePrefixRule(prefix="REF")],
    )


class StrictCacheEntryGroupStore(Protocol):
    """Keeps strict cache entry groups by code."""

    def find(self, code: str) -> StrictCacheEntryGroup | None: ...

    def save(self, item: StrictCacheEntryGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryGroup]: ...


@dataclass
class MemoryStrictCacheEntryGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryGroup]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryGroup) -> None:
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

    def list(self) -> list[StrictCacheEntryGroup]:
        out: list[StrictCacheEntryGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_group_store() -> StrictCacheEntryGroupStore:
    return MemoryStrictCacheEntryGroupStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryGroupStore
    entries: dict[str, StrictCacheEntryGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryGroup]:
        return self.inner.list()


def new_cached_strict_cache_entry_group_store(
    inner: MemoryStrictCacheEntryGroupStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryGroupStore:
    return CachedStrictCacheEntryGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryGroupQuery:
    """Selects strict cache entry groups. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryGroup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryGroup]) -> list[StrictCacheEntryGroup]:
        matched: list[StrictCacheEntryGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_groups(
    store: StrictCacheEntryGroupStore,
    query: StrictCacheEntryGroupQuery,
) -> list[StrictCacheEntryGroup]:
    return query.apply(store.list())


class StrictCacheEntryGroupAdjuster(Protocol):
    """One step of the strict cache entry group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCacheEntryGroup, value: float) -> float: ...


@dataclass
class TieredStrictCacheEntryGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictCacheEntryGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictCacheEntryGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictCacheEntryGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryStrictCacheEntryGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: StrictCacheEntryGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictCacheEntryGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCacheEntryGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictCacheEntryGroupEngine:
    """Runs the strict cache entry group steps in order and keeps a trace of each."""

    steps: list[StrictCacheEntryGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictCacheEntryGroup) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictCacheEntryGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_cache_entry_group_engine() -> StrictCacheEntryGroupEngine:
    return StrictCacheEntryGroupEngine(
        steps=[TieredStrictCacheEntryGroupAdjuster(bounds=[7063.0, 7354.0], rates=[0.99, 1.03]), CapStrictCacheEntryGroupAdjuster(cap=20061.0), CategoryStrictCacheEntryGroupAdjuster(factors={"online": 0.95}), RoundingStrictCacheEntryGroupAdjuster(step=0.1)],
        trace=[],
        floor=3.2,
        ceiling=49967.8,
    )


@dataclass
class StrictCacheEntryGroupReport:
    """Totals of strict cache entry groups by category."""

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


def build_strict_cache_entry_group_report(
    title: str,
    items: list[StrictCacheEntryGroup],
    clock: Clock,
) -> StrictCacheEntryGroupReport:
    groups: dict[str, list[StrictCacheEntryGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCacheEntryGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StrictCacheEntryGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_cache_entry_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92801.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92801.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_cache_entry_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-cache-entry-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_slots_for_group(items: list[DimensionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_strict_cache_entry_groups_from_slot(items: list[DimensionSlot]) -> list[StrictCacheEntryGroup]:
    out: list[StrictCacheEntryGroup] = []
    for item in items:
        derived = new_strict_cache_entry_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_strict_cache_entry_group(item: StrictCacheEntryGroup) -> str:
    return normalize_dimension_slot_code(item.code)
