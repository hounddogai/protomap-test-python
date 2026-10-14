"""Batched idle cluster milestones: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedIdleClusterMilestoneStatus(StrEnum):
    """Where a batched idle cluster milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedIdleClusterMilestone:
    """A batched idle cluster milestone. Its code is unique within a tenant."""

    code: str
    title: str
    schema_version: int
    partition: str
    region: str
    created_at: int
    locale: str
    score: float
    status: BatchedIdleClusterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIdleClusterMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedIdleClusterMilestoneStatus) -> bool:
        match self.status:
            case BatchedIdleClusterMilestoneStatus.OPEN:
                match next_:
                    case BatchedIdleClusterMilestoneStatus.REOPENED:
                        return True
                return False
            case BatchedIdleClusterMilestoneStatus.IN_REVIEW:
                return next_ == BatchedIdleClusterMilestoneStatus.REOPENED
            case BatchedIdleClusterMilestoneStatus.RESOLVED:
                match next_:
                    case BatchedIdleClusterMilestoneStatus.REOPENED | BatchedIdleClusterMilestoneStatus.ARCHIVED:
                        return True
                return False
            case BatchedIdleClusterMilestoneStatus.REOPENED:
                return next_ == BatchedIdleClusterMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedIdleClusterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched idle cluster milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.schema_version) * self.score, 2)

    def copy(self) -> BatchedIdleClusterMilestone:
        return BatchedIdleClusterMilestone(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            partition=self.partition,
            region=self.region,
            created_at=self.created_at,
            locale=self.locale,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_idle_cluster_milestone(code: str, title: str) -> BatchedIdleClusterMilestone:
    """Starts a batched idle cluster milestone in status open."""
    return BatchedIdleClusterMilestone(
        code=code,
        title=title,
        schema_version=0,
        partition="",
        region="",
        created_at=0,
        locale="",
        score=0.0,
        status=BatchedIdleClusterMilestoneStatus.OPEN,
    )


class BatchedIdleClusterMilestoneRule(Protocol):
    """A rule a batched idle cluster milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIdleClusterMilestone) -> list[str]: ...


@dataclass
class BatchedIdleClusterMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterMilestoneRegionLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterMilestone) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterMilestoneRequiredPartitionRule:
    message: str

    def check(self, item: BatchedIdleClusterMilestone) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterMilestoneValidator:
    """Runs every rule of a batched idle cluster milestone."""

    rules: list[BatchedIdleClusterMilestoneRule]

    def validate(self, item: BatchedIdleClusterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedIdleClusterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIdleClusterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_idle_cluster_milestone_validator() -> BatchedIdleClusterMilestoneValidator:
    return BatchedIdleClusterMilestoneValidator(
        rules=[BatchedIdleClusterMilestoneCodeLengthRule(max_length=80), BatchedIdleClusterMilestoneRegionLengthRule(max_length=255), BatchedIdleClusterMilestoneRequiredPartitionRule(message="batched idle cluster milestone needs an entry"), BatchedIdleClusterMilestoneTitleLengthRule(max_length=64)],
    )


class BatchedIdleClusterMilestoneStore(Protocol):
    """Keeps batched idle cluster milestones by code."""

    def find(self, code: str) -> BatchedIdleClusterMilestone | None: ...

    def save(self, item: BatchedIdleClusterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedIdleClusterMilestone]: ...


@dataclass
class MemoryBatchedIdleClusterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedIdleClusterMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedIdleClusterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedIdleClusterMilestone) -> None:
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

    def list(self) -> list[BatchedIdleClusterMilestone]:
        out: list[BatchedIdleClusterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_idle_cluster_milestone_store() -> BatchedIdleClusterMilestoneStore:
    return MemoryBatchedIdleClusterMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedIdleClusterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedIdleClusterMilestoneStore
    entries: dict[str, BatchedIdleClusterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedIdleClusterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedIdleClusterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedIdleClusterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedIdleClusterMilestone]:
        return self.inner.list()


def new_cached_batched_idle_cluster_milestone_store(
    inner: MemoryBatchedIdleClusterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedIdleClusterMilestoneStore:
    return CachedBatchedIdleClusterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedIdleClusterMilestoneQuery:
    """Selects batched idle cluster milestones. Empty fields match all."""

    region: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedIdleClusterMilestone) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedIdleClusterMilestone]) -> list[BatchedIdleClusterMilestone]:
        matched: list[BatchedIdleClusterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_idle_cluster_milestones(
    store: BatchedIdleClusterMilestoneStore,
    query: BatchedIdleClusterMilestoneQuery,
) -> list[BatchedIdleClusterMilestone]:
    return query.apply(store.list())


@dataclass
class BatchedIdleClusterMilestoneView:
    """How screens and exports show a batched idle cluster milestone."""

    code_text: str
    title: str
    schema_version: str
    partition_text: str
    region: str
    created_at: str
    locale: str
    score: str
    status_label: str


def to_batched_idle_cluster_milestone_view(item: BatchedIdleClusterMilestone) -> BatchedIdleClusterMilestoneView:
    return BatchedIdleClusterMilestoneView(
        code_text=item.code,
        title=item.title,
        schema_version=str(item.schema_version),
        partition_text=item.partition,
        region=truncate(item.region, 120),
        created_at=str(item.created_at),
        locale=item.locale,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_idle_cluster_milestone_views(
    items: list[BatchedIdleClusterMilestone],
) -> list[BatchedIdleClusterMilestoneView]:
    views: list[BatchedIdleClusterMilestoneView] = []
    for item in items:
        views.append(to_batched_idle_cluster_milestone_view(item))
    return views


def sum_batched_idle_cluster_milestone_view(view: BatchedIdleClusterMilestoneView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_created_at = int(view.created_at)
    parsed_score = float(view.score)
    return float(parsed_schema_version) + float(parsed_created_at) + parsed_score


@dataclass
class BatchedIdleClusterMilestoneReport:
    """Totals of batched idle cluster milestones by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_batched_idle_cluster_milestone_report(
    title: str,
    items: list[BatchedIdleClusterMilestone],
    clock: Clock,
) -> BatchedIdleClusterMilestoneReport:
    groups: dict[str, list[BatchedIdleClusterMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedIdleClusterMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return BatchedIdleClusterMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedIdleClusterMilestoneManager:
    """Moves batched idle cluster milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedIdleClusterMilestoneStore
    validator: BatchedIdleClusterMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedIdleClusterMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedIdleClusterMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_idle_cluster_milestone_manager(
    store: BatchedIdleClusterMilestoneStore,
    clock: Clock,
) -> BatchedIdleClusterMilestoneManager:
    return BatchedIdleClusterMilestoneManager(
        store=store,
        validator=default_batched_idle_cluster_milestone_validator(),
        clock=clock,
        journal=[],
    )


def batched_idle_cluster_milestone_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_idle_cluster_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
