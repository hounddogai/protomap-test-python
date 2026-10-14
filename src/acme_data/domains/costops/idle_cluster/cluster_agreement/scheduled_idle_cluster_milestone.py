"""Scheduled idle cluster milestones: the record, its validation rules, stores, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.rollup.manual_storage_tier_rollup import (
    ManualStorageTierRollup,
    classify_manual_storage_tier_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledIdleClusterMilestoneStatus(StrEnum):
    """Where a scheduled idle cluster milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledIdleClusterMilestone:
    """One scheduled idle cluster milestone, with what the planners need to act on it."""

    code: str
    name: str
    quantity: int
    ends_at: int
    tags: list[str]
    status: ScheduledIdleClusterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterMilestoneStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterMilestoneStatus.OPEN:
                return next_ == ScheduledIdleClusterMilestoneStatus.IN_REVIEW or next_ == ScheduledIdleClusterMilestoneStatus.REOPENED
            case ScheduledIdleClusterMilestoneStatus.IN_REVIEW:
                return next_ == ScheduledIdleClusterMilestoneStatus.RESOLVED or next_ == ScheduledIdleClusterMilestoneStatus.REOPENED
            case ScheduledIdleClusterMilestoneStatus.RESOLVED:
                match next_:
                    case ScheduledIdleClusterMilestoneStatus.REOPENED | ScheduledIdleClusterMilestoneStatus.ARCHIVED:
                        return True
                return False
            case ScheduledIdleClusterMilestoneStatus.REOPENED:
                match next_:
                    case ScheduledIdleClusterMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledIdleClusterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled idle cluster milestone'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.quantity) * float(self.ends_at), 2)

    def copy(self) -> ScheduledIdleClusterMilestone:
        return ScheduledIdleClusterMilestone(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            ends_at=self.ends_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_idle_cluster_milestone(code: str, name: str) -> ScheduledIdleClusterMilestone:
    """Starts a scheduled idle cluster milestone in status open."""
    return ScheduledIdleClusterMilestone(
        code=code,
        name=name,
        quantity=0,
        ends_at=0,
        tags=[],
        status=ScheduledIdleClusterMilestoneStatus.OPEN,
    )


class ScheduledIdleClusterMilestoneRule(Protocol):
    """A rule a scheduled idle cluster milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]: ...


@dataclass
class ScheduledIdleClusterMilestoneEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledIdleClusterMilestoneNameLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterMilestoneQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledIdleClusterMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIdleClusterMilestoneAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class ScheduledIdleClusterMilestoneValidator:
    """Runs every rule of a scheduled idle cluster milestone."""

    rules: list[ScheduledIdleClusterMilestoneRule]

    def validate(self, item: ScheduledIdleClusterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_milestone_validator() -> ScheduledIdleClusterMilestoneValidator:
    return ScheduledIdleClusterMilestoneValidator(
        rules=[ScheduledIdleClusterMilestoneEndsAtRangeRule(min=3600, max=86400), ScheduledIdleClusterMilestoneNameLengthRule(max_length=16), ScheduledIdleClusterMilestoneQuantityRangeRule(min=64, max=80), ScheduledIdleClusterMilestoneCodePrefixRule(prefix="X"), ScheduledIdleClusterMilestoneAllowedNameRule(allowed=["tiered", "pending"])],
    )


class ScheduledIdleClusterMilestoneStore(Protocol):
    """Keeps scheduled idle cluster milestones by code."""

    def find(self, code: str) -> ScheduledIdleClusterMilestone | None: ...

    def save(self, item: ScheduledIdleClusterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIdleClusterMilestone]: ...


@dataclass
class MemoryScheduledIdleClusterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIdleClusterMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledIdleClusterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIdleClusterMilestone) -> None:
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

    def list(self) -> list[ScheduledIdleClusterMilestone]:
        out: list[ScheduledIdleClusterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_idle_cluster_milestone_store() -> ScheduledIdleClusterMilestoneStore:
    return MemoryScheduledIdleClusterMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledIdleClusterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIdleClusterMilestoneStore
    entries: dict[str, ScheduledIdleClusterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIdleClusterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIdleClusterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIdleClusterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIdleClusterMilestone]:
        return self.inner.list()


def new_cached_scheduled_idle_cluster_milestone_store(
    inner: MemoryScheduledIdleClusterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIdleClusterMilestoneStore:
    return CachedScheduledIdleClusterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIdleClusterMilestoneQuery:
    """Selects scheduled idle cluster milestones. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIdleClusterMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIdleClusterMilestone]) -> list[ScheduledIdleClusterMilestone]:
        matched: list[ScheduledIdleClusterMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_idle_cluster_milestones(
    store: ScheduledIdleClusterMilestoneStore,
    query: ScheduledIdleClusterMilestoneQuery,
) -> list[ScheduledIdleClusterMilestone]:
    return query.apply(store.list())


@dataclass
class ScheduledIdleClusterMilestoneView:
    """How screens and exports show a scheduled idle cluster milestone."""

    code: str
    name: str
    quantity: str
    ends_at: str
    status_label: str


def to_scheduled_idle_cluster_milestone_view(
    item: ScheduledIdleClusterMilestone,
) -> ScheduledIdleClusterMilestoneView:
    return ScheduledIdleClusterMilestoneView(
        code=truncate(item.code, 40),
        name=item.name,
        quantity=str(item.quantity),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_idle_cluster_milestone_views(
    items: list[ScheduledIdleClusterMilestone],
) -> list[ScheduledIdleClusterMilestoneView]:
    views: list[ScheduledIdleClusterMilestoneView] = []
    for item in items:
        views.append(to_scheduled_idle_cluster_milestone_view(item))
    return views


def sum_scheduled_idle_cluster_milestone_view(view: ScheduledIdleClusterMilestoneView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_quantity) + float(parsed_ends_at)


@dataclass
class ScheduledIdleClusterMilestoneReport:
    """Totals of scheduled idle cluster milestones by name."""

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


def build_scheduled_idle_cluster_milestone_report(
    title: str,
    items: list[ScheduledIdleClusterMilestone],
    clock: Clock,
) -> ScheduledIdleClusterMilestoneReport:
    groups: dict[str, list[ScheduledIdleClusterMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledIdleClusterMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ScheduledIdleClusterMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_idle_cluster_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59198.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59198.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_idle_cluster_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_idle_cluster_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_manual_storage_tier_rollups_for_milestone(items: list[ManualStorageTierRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_scheduled_idle_cluster_milestones_from_rollup(
    items: list[ManualStorageTierRollup],
) -> list[ScheduledIdleClusterMilestone]:
    out: list[ScheduledIdleClusterMilestone] = []
    for item in items:
        derived = new_scheduled_idle_cluster_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_scheduled_idle_cluster_milestone(item: ScheduledIdleClusterMilestone) -> str:
    return classify_manual_storage_tier_rollup(item.projected_value())
