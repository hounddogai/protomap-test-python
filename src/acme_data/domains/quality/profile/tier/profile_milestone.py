"""Profile milestones: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.metric.manual_incident_metric import (
    ManualIncidentMetric,
    normalize_manual_incident_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileMilestoneStatus(StrEnum):
    """Where a profile milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ProfileMilestone:
    """One profile milestone, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    budget: float
    limit: int
    status: ProfileMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ProfileMilestoneStatus) -> bool:
        match self.status:
            case ProfileMilestoneStatus.IDLE:
                return next_ == ProfileMilestoneStatus.DRAINING
            case ProfileMilestoneStatus.WARMING:
                match next_:
                    case ProfileMilestoneStatus.READY:
                        return True
                return False
            case ProfileMilestoneStatus.READY:
                return next_ == ProfileMilestoneStatus.DRAINING or next_ == ProfileMilestoneStatus.STOPPED
            case ProfileMilestoneStatus.DRAINING:
                return next_ == ProfileMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: ProfileMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'profile milestone'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.limit) + self.budget, 2)

    def copy(self) -> ProfileMilestone:
        return ProfileMilestone(
            code=self.code,
            label=self.label,
            approved=self.approved,
            budget=self.budget,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_milestone(code: str, label: str) -> ProfileMilestone:
    """Starts a profile milestone in status idle."""
    return ProfileMilestone(
        code=code,
        label=label,
        approved=False,
        budget=0.0,
        limit=0,
        status=ProfileMilestoneStatus.IDLE,
    )


class ProfileMilestoneStore(Protocol):
    """Keeps profile milestones by code."""

    def find(self, code: str) -> ProfileMilestone | None: ...

    def save(self, item: ProfileMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileMilestone]: ...


@dataclass
class MemoryProfileMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileMilestone]
    order: list[str]

    def find(self, code: str) -> ProfileMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileMilestone) -> None:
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

    def list(self) -> list[ProfileMilestone]:
        out: list[ProfileMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_milestone_store() -> ProfileMilestoneStore:
    return MemoryProfileMilestoneStore(items={}, order=[])


@dataclass
class CachedProfileMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileMilestoneStore
    entries: dict[str, ProfileMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileMilestone]:
        return self.inner.list()


def new_cached_profile_milestone_store(
    inner: MemoryProfileMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ProfileMilestoneStore:
    return CachedProfileMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileMilestoneQuery:
    """Selects profile milestones. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileMilestone]) -> list[ProfileMilestone]:
        matched: list[ProfileMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_milestones(store: ProfileMilestoneStore, query: ProfileMilestoneQuery) -> list[ProfileMilestone]:
    return query.apply(store.list())


@dataclass
class ProfileMilestoneReport:
    """Totals of profile milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_profile_milestone_report(
    title: str,
    items: list[ProfileMilestone],
    clock: Clock,
) -> ProfileMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_profile_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85484.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85484.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_profile_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_incident_metrics_for_milestone(items: list[ManualIncidentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_profile_milestones_from_metric(items: list[ManualIncidentMetric]) -> list[ProfileMilestone]:
    out: list[ProfileMilestone] = []
    for item in items:
        derived = new_profile_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_profile_milestone(item: ProfileMilestone) -> str:
    return normalize_manual_incident_metric_code(item.code)
