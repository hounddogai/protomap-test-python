"""Scheduled view milestones: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledViewMilestoneStatus(StrEnum):
    """Where a scheduled view milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledViewMilestone:
    """One scheduled view milestone, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    timezone: str
    grace_days: int
    active: bool
    ceiling: float
    status: ScheduledViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledViewMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledViewMilestoneStatus) -> bool:
        match self.status:
            case ScheduledViewMilestoneStatus.PLANNED:
                return next_ == ScheduledViewMilestoneStatus.SCHEDULED or next_ == ScheduledViewMilestoneStatus.CANCELLED
            case ScheduledViewMilestoneStatus.SCHEDULED:
                return next_ == ScheduledViewMilestoneStatus.CANCELLED
            case ScheduledViewMilestoneStatus.IN_PROGRESS:
                match next_:
                    case ScheduledViewMilestoneStatus.COMPLETED | ScheduledViewMilestoneStatus.CANCELLED:
                        return True
                return False
            case ScheduledViewMilestoneStatus.COMPLETED:
                return next_ == ScheduledViewMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) - self.ceiling, 2)

    def copy(self) -> ScheduledViewMilestone:
        return ScheduledViewMilestone(
            code=self.code,
            name=self.name,
            margin=self.margin,
            timezone=self.timezone,
            grace_days=self.grace_days,
            active=self.active,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_view_milestone(code: str, name: str) -> ScheduledViewMilestone:
    """Starts a scheduled view milestone in status planned."""
    return ScheduledViewMilestone(
        code=code,
        name=name,
        margin=0.0,
        timezone="",
        grace_days=0,
        active=False,
        ceiling=0.0,
        status=ScheduledViewMilestoneStatus.PLANNED,
    )


class ScheduledViewMilestoneStore(Protocol):
    """Keeps scheduled view milestones by code."""

    def find(self, code: str) -> ScheduledViewMilestone | None: ...

    def save(self, item: ScheduledViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledViewMilestone]: ...


@dataclass
class MemoryScheduledViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledViewMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledViewMilestone) -> None:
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

    def list(self) -> list[ScheduledViewMilestone]:
        out: list[ScheduledViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_view_milestone_store() -> ScheduledViewMilestoneStore:
    return MemoryScheduledViewMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledViewMilestoneStore
    entries: dict[str, ScheduledViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledViewMilestone]:
        return self.inner.list()


def new_cached_scheduled_view_milestone_store(
    inner: MemoryScheduledViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledViewMilestoneStore:
    return CachedScheduledViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledViewMilestoneQuery:
    """Selects scheduled view milestones. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledViewMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledViewMilestone]) -> list[ScheduledViewMilestone]:
        matched: list[ScheduledViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_view_milestones(
    store: ScheduledViewMilestoneStore,
    query: ScheduledViewMilestoneQuery,
) -> list[ScheduledViewMilestone]:
    return query.apply(store.list())


@dataclass
class ScheduledViewMilestoneView:
    """How screens and exports show a scheduled view milestone."""

    code: str
    name: str
    margin_text: str
    timezone: str
    grace_days: str
    active: str
    ceiling_text: str
    status_label: str


def to_scheduled_view_milestone_view(item: ScheduledViewMilestone) -> ScheduledViewMilestoneView:
    return ScheduledViewMilestoneView(
        code=item.code,
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        timezone=item.timezone,
        grace_days=str(item.grace_days),
        active=f"{item.active}",
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_view_milestone_views(items: list[ScheduledViewMilestone]) -> list[ScheduledViewMilestoneView]:
    views: list[ScheduledViewMilestoneView] = []
    for item in items:
        views.append(to_scheduled_view_milestone_view(item))
    return views


def sum_scheduled_view_milestone_view(view: ScheduledViewMilestoneView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_grace_days = int(view.grace_days)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_margin + float(parsed_grace_days) + parsed_ceiling


@dataclass
class ScheduledViewMilestoneReport:
    """Totals of scheduled view milestones by name."""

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


def build_scheduled_view_milestone_report(
    title: str,
    items: list[ScheduledViewMilestone],
    clock: Clock,
) -> ScheduledViewMilestoneReport:
    groups: dict[str, list[ScheduledViewMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledViewMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ScheduledViewMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_view_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13642.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13642.0:
            break
        spent += amount
        accepted += 1
    return accepted
