"""Snapshot rules: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.reservation.fallback_snapshot_reservation import (
    normalize_fallback_snapshot_reservation_code,
)
from acme_data.domains.notebooks.snapshot.reservation.snapshot_tier import SnapshotTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotRuleStatus(StrEnum):
    """Where a snapshot rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotRule:
    """A snapshot rule as the snapshot team keeps it."""

    code: str
    title: str
    tags: list[str]
    limit: int
    freshness_hours: int
    approved: bool
    locale: str
    status: SnapshotRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotRuleStatus) -> bool:
        match self.status:
            case SnapshotRuleStatus.DRAFT:
                return next_ == SnapshotRuleStatus.ACTIVE
            case SnapshotRuleStatus.PENDING:
                match next_:
                    case SnapshotRuleStatus.CLOSED:
                        return True
                return False
            case SnapshotRuleStatus.ACTIVE:
                return next_ == SnapshotRuleStatus.SUSPENDED or next_ == SnapshotRuleStatus.CLOSED
            case SnapshotRuleStatus.SUSPENDED:
                match next_:
                    case SnapshotRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'snapshot rule'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.limit), 2)

    def copy(self) -> SnapshotRule:
        return SnapshotRule(
            code=self.code,
            title=self.title,
            tags=self.tags,
            limit=self.limit,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_snapshot_rule(code: str, title: str) -> SnapshotRule:
    """Starts a snapshot rule in status draft."""
    return SnapshotRule(
        code=code,
        title=title,
        tags=[],
        limit=0,
        freshness_hours=0,
        approved=False,
        locale="",
        status=SnapshotRuleStatus.DRAFT,
    )


class SnapshotRuleStore(Protocol):
    """Keeps snapshot rules by code."""

    def find(self, code: str) -> SnapshotRule | None: ...

    def save(self, item: SnapshotRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotRule]: ...


@dataclass
class MemorySnapshotRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotRule]
    order: list[str]

    def find(self, code: str) -> SnapshotRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotRule) -> None:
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

    def list(self) -> list[SnapshotRule]:
        out: list[SnapshotRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_rule_store() -> SnapshotRuleStore:
    return MemorySnapshotRuleStore(items={}, order=[])


@dataclass
class CachedSnapshotRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotRuleStore
    entries: dict[str, SnapshotRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotRule]:
        return self.inner.list()


def new_cached_snapshot_rule_store(inner: MemorySnapshotRuleStore, ttl: int, clock: Clock) -> SnapshotRuleStore:
    return CachedSnapshotRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotRuleQuery:
    """Selects snapshot rules. Empty fields match all."""

    locale: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotRule) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotRule]) -> list[SnapshotRule]:
        matched: list[SnapshotRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_rules(store: SnapshotRuleStore, query: SnapshotRuleQuery) -> list[SnapshotRule]:
    return query.apply(store.list())


class SnapshotRuleModifier(Protocol):
    """One step of the snapshot rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotRule, value: float) -> float: ...


@dataclass
class LocaleSnapshotRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SnapshotRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SnapshotRuleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: SnapshotRule, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredSnapshotRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSnapshotRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotRuleEngine:
    """Runs the snapshot rule steps in order and keeps a trace of each."""

    steps: list[SnapshotRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotRule) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[SnapshotRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_rule_engine() -> SnapshotRuleEngine:
    return SnapshotRuleEngine(
        steps=[LocaleSnapshotRuleAdjuster(factors={"retail": 1.31, "west": 1.33, "central": 0.82}), SnapshotRuleFreshnessHoursOffsetAdjuster(weight=1.59), TieredSnapshotRuleAdjuster(bounds=[4107.0, 6487.0, 7873.0, 8033.0], rates=[0.88, 1.1, 1.2, 0.94]), PercentSnapshotRuleAdjuster(percent=17.7)],
        trace=[],
        floor=2.9,
        ceiling=31974.5,
    )


@dataclass
class SnapshotRuleReport:
    """Totals of snapshot rules by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_snapshot_rule_report(title: str, items: list[SnapshotRule], clock: Clock) -> SnapshotRuleReport:
    groups: dict[str, list[SnapshotRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return SnapshotRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_snapshot_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_snapshot_tiers_for_rule(items: list[SnapshotTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_snapshot_rules_from_tier(items: list[SnapshotTier]) -> list[SnapshotRule]:
    out: list[SnapshotRule] = []
    for item in items:
        derived = new_snapshot_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_snapshot_rule(item: SnapshotRule) -> str:
    return normalize_fallback_snapshot_reservation_code(item.code)
