"""Tiered budget milestones: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.targets.global_idle_cluster_schedule import GlobalIdleClusterSchedule
from acme_data.domains.costops.idle_cluster.targets.legacy_idle_cluster_summary import (
    legacy_idle_cluster_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBudgetMilestoneStatus(StrEnum):
    """Where a tiered budget milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredBudgetMilestone:
    """A tiered budget milestone. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    owner_id: str
    amount: float
    checksum: str
    status: TieredBudgetMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBudgetMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredBudgetMilestoneStatus) -> bool:
        match self.status:
            case TieredBudgetMilestoneStatus.PLANNED:
                return next_ == TieredBudgetMilestoneStatus.IN_PROGRESS
            case TieredBudgetMilestoneStatus.SCHEDULED:
                match next_:
                    case TieredBudgetMilestoneStatus.COMPLETED:
                        return True
                return False
            case TieredBudgetMilestoneStatus.IN_PROGRESS:
                return next_ == TieredBudgetMilestoneStatus.COMPLETED or next_ == TieredBudgetMilestoneStatus.CANCELLED
            case TieredBudgetMilestoneStatus.COMPLETED:
                match next_:
                    case TieredBudgetMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBudgetMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered budget milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) + self.amount, 2)

    def copy(self) -> TieredBudgetMilestone:
        return TieredBudgetMilestone(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            amount=self.amount,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_budget_milestone(code: str, title: str) -> TieredBudgetMilestone:
    """Starts a tiered budget milestone in status planned."""
    return TieredBudgetMilestone(
        code=code,
        title=title,
        bytes_scanned=0,
        owner_id="",
        amount=0.0,
        checksum="",
        status=TieredBudgetMilestoneStatus.PLANNED,
    )


class TieredBudgetMilestoneRule(Protocol):
    """A rule a tiered budget milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredBudgetMilestone) -> list[str]: ...


@dataclass
class TieredBudgetMilestoneRequiredTitleRule:
    message: str

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredBudgetMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class TieredBudgetMilestoneChecksumLengthRule:
    max_length: int

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetMilestoneRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetMilestoneOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredBudgetMilestone) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetMilestoneValidator:
    """Runs every rule of a tiered budget milestone."""

    rules: list[TieredBudgetMilestoneRule]

    def validate(self, item: TieredBudgetMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredBudgetMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBudgetMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_budget_milestone_validator() -> TieredBudgetMilestoneValidator:
    return TieredBudgetMilestoneValidator(
        rules=[TieredBudgetMilestoneRequiredTitleRule(message="tiered budget milestone needs an entry"), TieredBudgetMilestoneBytesScannedRangeRule(min=32, max=120), TieredBudgetMilestoneAllowedCodeRule(allowed=["default", "global"]), TieredBudgetMilestoneChecksumLengthRule(max_length=3600), TieredBudgetMilestoneRequiredOwnerIdRule(message="tiered budget milestone needs an entry"), TieredBudgetMilestoneOwnerIdLengthRule(max_length=255)],
    )


class TieredBudgetMilestoneStore(Protocol):
    """Keeps tiered budget milestones by code."""

    def find(self, code: str) -> TieredBudgetMilestone | None: ...

    def save(self, item: TieredBudgetMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBudgetMilestone]: ...


@dataclass
class MemoryTieredBudgetMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBudgetMilestone]
    order: list[str]

    def find(self, code: str) -> TieredBudgetMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBudgetMilestone) -> None:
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

    def list(self) -> list[TieredBudgetMilestone]:
        out: list[TieredBudgetMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_budget_milestone_store() -> TieredBudgetMilestoneStore:
    return MemoryTieredBudgetMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredBudgetMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBudgetMilestoneStore
    entries: dict[str, TieredBudgetMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBudgetMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBudgetMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBudgetMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBudgetMilestone]:
        return self.inner.list()


def new_cached_tiered_budget_milestone_store(
    inner: MemoryTieredBudgetMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredBudgetMilestoneStore:
    return CachedTieredBudgetMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBudgetMilestoneQuery:
    """Selects tiered budget milestones. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBudgetMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBudgetMilestone]) -> list[TieredBudgetMilestone]:
        matched: list[TieredBudgetMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_budget_milestones(
    store: TieredBudgetMilestoneStore,
    query: TieredBudgetMilestoneQuery,
) -> list[TieredBudgetMilestone]:
    return query.apply(store.list())


@dataclass
class TieredBudgetMilestoneReport:
    """Totals of tiered budget milestones by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_budget_milestone_report(
    title: str,
    items: list[TieredBudgetMilestone],
    clock: Clock,
) -> TieredBudgetMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredBudgetMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_budget_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_budget_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_budget_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-budget-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_idle_cluster_schedules_for_milestone(
    items: list[GlobalIdleClusterSchedule],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_tiered_budget_milestones_from_schedule(
    items: list[GlobalIdleClusterSchedule],
) -> list[TieredBudgetMilestone]:
    out: list[TieredBudgetMilestone] = []
    for item in items:
        derived = new_tiered_budget_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_tiered_budget_milestone(item: TieredBudgetMilestone) -> str:
    return legacy_idle_cluster_summary_bucket(item.net_total())
