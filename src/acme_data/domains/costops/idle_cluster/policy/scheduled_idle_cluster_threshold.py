"""Scheduled idle cluster thresholds: the record, its validation rules, stores, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.seasonal_cost_target.global_query_cost_estimate import (
    GlobalQueryCostEstimate,
    classify_global_query_cost_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledIdleClusterThresholdStatus(StrEnum):
    """Where a scheduled idle cluster threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledIdleClusterThreshold:
    """The record of a scheduled idle cluster threshold and its current status."""

    code: str
    name: str
    category: str
    updated_at: int
    ratio: float
    pinned: bool
    ends_at: int
    status: ScheduledIdleClusterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterThresholdStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterThresholdStatus.CREATED:
                return next_ == ScheduledIdleClusterThresholdStatus.PUBLISHED
            case ScheduledIdleClusterThresholdStatus.VALIDATED:
                match next_:
                    case ScheduledIdleClusterThresholdStatus.PUBLISHED | ScheduledIdleClusterThresholdStatus.RETIRED:
                        return True
                return False
            case ScheduledIdleClusterThresholdStatus.PUBLISHED:
                return next_ == ScheduledIdleClusterThresholdStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledIdleClusterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) + self.ratio, 2)

    def copy(self) -> ScheduledIdleClusterThreshold:
        return ScheduledIdleClusterThreshold(
            code=self.code,
            name=self.name,
            category=self.category,
            updated_at=self.updated_at,
            ratio=self.ratio,
            pinned=self.pinned,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_idle_cluster_threshold(code: str, name: str) -> ScheduledIdleClusterThreshold:
    """Starts a scheduled idle cluster threshold in status created."""
    return ScheduledIdleClusterThreshold(
        code=code,
        name=name,
        category="",
        updated_at=0,
        ratio=0.0,
        pinned=False,
        ends_at=0,
        status=ScheduledIdleClusterThresholdStatus.CREATED,
    )


class ScheduledIdleClusterThresholdRule(Protocol):
    """A rule a scheduled idle cluster threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]: ...


@dataclass
class ScheduledIdleClusterThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIdleClusterThresholdRequiredCodeRule:
    message: str

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIdleClusterThresholdRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledIdleClusterThresholdRequiredNameRule:
    message: str

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIdleClusterThresholdNameLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIdleClusterThresholdValidator:
    """Runs every rule of a scheduled idle cluster threshold."""

    rules: list[ScheduledIdleClusterThresholdRule]

    def validate(self, item: ScheduledIdleClusterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_threshold_validator() -> ScheduledIdleClusterThresholdValidator:
    return ScheduledIdleClusterThresholdValidator(
        rules=[ScheduledIdleClusterThresholdCodePrefixRule(prefix="ACM"), ScheduledIdleClusterThresholdRequiredCodeRule(message="scheduled idle cluster threshold needs this field"), ScheduledIdleClusterThresholdRatioRangeRule(min=6.3, max=730.7), ScheduledIdleClusterThresholdRequiredNameRule(message="scheduled idle cluster threshold needs this field"), ScheduledIdleClusterThresholdNameLengthRule(max_length=3600), ScheduledIdleClusterThresholdUpdatedAtRangeRule(min=16, max=32)],
    )


class ScheduledIdleClusterThresholdStore(Protocol):
    """Keeps scheduled idle cluster thresholds by code."""

    def find(self, code: str) -> ScheduledIdleClusterThreshold | None: ...

    def save(self, item: ScheduledIdleClusterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterThreshold]: ...


@dataclass
class MemoryScheduledIdleClusterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterThreshold) -> None:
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

    def list(self) -> list[ScheduledIdleClusterThreshold]:
        out: list[ScheduledIdleClusterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_threshold_store() -> ScheduledIdleClusterThresholdStore:
    return MemoryScheduledIdleClusterThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterThresholdStore
    entries: dict[str, ScheduledIdleClusterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterThreshold]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_threshold_store(
    inner: MemoryScheduledIdleClusterThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterThresholdStore:
    return CachedScheduledIdleClusterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterThresholdQuery:
    """Selects scheduled idle cluster thresholds. Empty fields match all."""

    category: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterThreshold]) -> list[ScheduledIdleClusterThreshold]:
        matched: list[ScheduledIdleClusterThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_thresholds(
    store: ScheduledIdleClusterThresholdStore,
    query: ScheduledIdleClusterThresholdQuery,
) -> list[ScheduledIdleClusterThreshold]:
    return query.apply(store.list())


@dataclass
class ScheduledIdleClusterThresholdReport:
    """Totals of scheduled idle cluster thresholds by category."""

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


def build_scheduled_idle_cluster_threshold_report(
    title: str,
    items: list[ScheduledIdleClusterThreshold],
    clock: Clock,
) -> ScheduledIdleClusterThresholdReport:
    groups: dict[str, list[ScheduledIdleClusterThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledIdleClusterThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ScheduledIdleClusterThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_idle_cluster_threshold(score: float) -> str:
    """Names the band a scheduled idle cluster threshold score falls in."""
    if score < 11.3:
        return "ok"
    if score < 15.9:
        return "critical"
    if score < 23.3:
        return "high"
    return "minimal"


def scheduled_idle_cluster_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56371.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56371.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_global_query_cost_estimates_for_threshold(items: list[GlobalQueryCostEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_scheduled_idle_cluster_thresholds_from_estimate(
    items: list[GlobalQueryCostEstimate],
) -> list[ScheduledIdleClusterThreshold]:
    out: list[ScheduledIdleClusterThreshold] = []
    for item in items:
        derived = new_scheduled_idle_cluster_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_scheduled_idle_cluster_threshold(item: ScheduledIdleClusterThreshold) -> str:
    return classify_global_query_cost_estimate(item.weighted_exposure())
