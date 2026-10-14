"""Weighted cache entry milestones: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.request.batched_dimension_request import BatchedDimensionRequest
from acme_data.domains.semantic.dimension.request.dimension_milestone import dimension_milestone_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedCacheEntryMilestoneStatus(StrEnum):
    """Where a weighted cache entry milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCacheEntryMilestone:
    """The record of a weighted cache entry milestone and its current status."""

    code: str
    title: str
    owner_id: str
    segment: str
    reviewer: str
    limit: int
    summary: str
    phone: str
    status: WeightedCacheEntryMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCacheEntryMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCacheEntryMilestoneStatus) -> bool:
        match self.status:
            case WeightedCacheEntryMilestoneStatus.PLANNED:
                return next_ == WeightedCacheEntryMilestoneStatus.COMPLETED
            case WeightedCacheEntryMilestoneStatus.SCHEDULED:
                return next_ == WeightedCacheEntryMilestoneStatus.IN_PROGRESS or next_ == WeightedCacheEntryMilestoneStatus.CANCELLED
            case WeightedCacheEntryMilestoneStatus.IN_PROGRESS:
                return next_ == WeightedCacheEntryMilestoneStatus.COMPLETED
            case WeightedCacheEntryMilestoneStatus.COMPLETED:
                return next_ == WeightedCacheEntryMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedCacheEntryMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cache entry milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> WeightedCacheEntryMilestone:
        return WeightedCacheEntryMilestone(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            segment=self.segment,
            reviewer=self.reviewer,
            limit=self.limit,
            summary=self.summary,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_cache_entry_milestone(code: str, title: str) -> WeightedCacheEntryMilestone:
    """Starts a weighted cache entry milestone in status planned."""
    return WeightedCacheEntryMilestone(
        code=code,
        title=title,
        owner_id="",
        segment="",
        reviewer="",
        limit=0,
        summary="",
        phone="",
        status=WeightedCacheEntryMilestoneStatus.PLANNED,
    )


class WeightedCacheEntryMilestoneRule(Protocol):
    """A rule a weighted cache entry milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCacheEntryMilestone) -> list[str]: ...


@dataclass
class WeightedCacheEntryMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryMilestoneLimitRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCacheEntryMilestone) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCacheEntryMilestoneSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedCacheEntryMilestone) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCacheEntryMilestoneValidator:
    """Runs every rule of a weighted cache entry milestone."""

    rules: list[WeightedCacheEntryMilestoneRule]

    def validate(self, item: WeightedCacheEntryMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCacheEntryMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCacheEntryMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cache_entry_milestone_validator() -> WeightedCacheEntryMilestoneValidator:
    return WeightedCacheEntryMilestoneValidator(
        rules=[WeightedCacheEntryMilestoneCodeLengthRule(max_length=86400), WeightedCacheEntryMilestoneLimitRangeRule(min=120, max=1000), WeightedCacheEntryMilestoneSegmentLengthRule(max_length=120)],
    )


class WeightedCacheEntryMilestoneStore(Protocol):
    """Keeps weighted cache entry milestones by code."""

    def find(self, code: str) -> WeightedCacheEntryMilestone | None: ...

    def save(self, item: WeightedCacheEntryMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCacheEntryMilestone]: ...


@dataclass
class MemoryWeightedCacheEntryMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCacheEntryMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedCacheEntryMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCacheEntryMilestone) -> None:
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

    def list(self) -> list[WeightedCacheEntryMilestone]:
        out: list[WeightedCacheEntryMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cache_entry_milestone_store() -> WeightedCacheEntryMilestoneStore:
    return MemoryWeightedCacheEntryMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedCacheEntryMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCacheEntryMilestoneStore
    entries: dict[str, WeightedCacheEntryMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCacheEntryMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCacheEntryMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCacheEntryMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCacheEntryMilestone]:
        return self.inner.list()


def new_cached_weighted_cache_entry_milestone_store(
    inner: MemoryWeightedCacheEntryMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedCacheEntryMilestoneStore:
    return CachedWeightedCacheEntryMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCacheEntryMilestoneQuery:
    """Selects weighted cache entry milestones. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCacheEntryMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCacheEntryMilestone]) -> list[WeightedCacheEntryMilestone]:
        matched: list[WeightedCacheEntryMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cache_entry_milestones(
    store: WeightedCacheEntryMilestoneStore,
    query: WeightedCacheEntryMilestoneQuery,
) -> list[WeightedCacheEntryMilestone]:
    return query.apply(store.list())


@dataclass
class WeightedCacheEntryMilestoneReport:
    """Totals of weighted cache entry milestones by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_weighted_cache_entry_milestone_report(
    title: str,
    items: list[WeightedCacheEntryMilestone],
    clock: Clock,
) -> WeightedCacheEntryMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCacheEntryMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCacheEntryMilestoneWorkflow:
    """Moves weighted cache entry milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedCacheEntryMilestoneStore
    validator: WeightedCacheEntryMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cache entry milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCacheEntryMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cache entry milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCacheEntryMilestoneStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cache_entry_milestone_workflow(
    store: WeightedCacheEntryMilestoneStore,
    clock: Clock,
) -> WeightedCacheEntryMilestoneWorkflow:
    return WeightedCacheEntryMilestoneWorkflow(
        store=store,
        validator=default_weighted_cache_entry_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_weighted_cache_entry_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cache-entry-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_cache_entry_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_dimension_requests_for_milestone(items: list[BatchedDimensionRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_weighted_cache_entry_milestones_from_request(
    items: list[BatchedDimensionRequest],
) -> list[WeightedCacheEntryMilestone]:
    out: list[WeightedCacheEntryMilestone] = []
    for item in items:
        derived = new_weighted_cache_entry_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_weighted_cache_entry_milestone(item: WeightedCacheEntryMilestone) -> float:
    return dimension_milestone_weight(4, True)
