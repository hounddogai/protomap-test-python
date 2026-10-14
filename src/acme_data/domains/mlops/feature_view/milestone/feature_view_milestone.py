"""Feature view milestones: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewMilestoneStatus(StrEnum):
    """Where a feature view milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FeatureViewMilestone:
    """One feature view milestone, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    notes: str
    floor_value: float
    channel: str
    status: FeatureViewMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewMilestoneStatus) -> bool:
        match self.status:
            case FeatureViewMilestoneStatus.DRAFT:
                return next_ == FeatureViewMilestoneStatus.PENDING or next_ == FeatureViewMilestoneStatus.ACTIVE
            case FeatureViewMilestoneStatus.PENDING:
                match next_:
                    case FeatureViewMilestoneStatus.ACTIVE | FeatureViewMilestoneStatus.CLOSED:
                        return True
                return False
            case FeatureViewMilestoneStatus.ACTIVE:
                match next_:
                    case FeatureViewMilestoneStatus.SUSPENDED | FeatureViewMilestoneStatus.CLOSED:
                        return True
                return False
            case FeatureViewMilestoneStatus.SUSPENDED:
                match next_:
                    case FeatureViewMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> FeatureViewMilestone:
        return FeatureViewMilestone(
            code=self.code,
            name=self.name,
            approved=self.approved,
            notes=self.notes,
            floor_value=self.floor_value,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_feature_view_milestone(code: str, name: str) -> FeatureViewMilestone:
    """Starts a feature view milestone in status draft."""
    return FeatureViewMilestone(
        code=code,
        name=name,
        approved=False,
        notes="",
        floor_value=0.0,
        channel="",
        status=FeatureViewMilestoneStatus.DRAFT,
    )


class FeatureViewMilestoneStore(Protocol):
    """Keeps feature view milestones by code."""

    def find(self, code: str) -> FeatureViewMilestone | None: ...

    def save(self, item: FeatureViewMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewMilestone]: ...


@dataclass
class MemoryFeatureViewMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewMilestone]
    order: list[str]

    def find(self, code: str) -> FeatureViewMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewMilestone) -> None:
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

    def list(self) -> list[FeatureViewMilestone]:
        out: list[FeatureViewMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_milestone_store() -> FeatureViewMilestoneStore:
    return MemoryFeatureViewMilestoneStore(items={}, order=[])


@dataclass
class CachedFeatureViewMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewMilestoneStore
    entries: dict[str, FeatureViewMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewMilestone]:
        return self.inner.list()


def new_cached_feature_view_milestone_store(
    inner: MemoryFeatureViewMilestoneStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewMilestoneStore:
    return CachedFeatureViewMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewMilestoneQuery:
    """Selects feature view milestones. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewMilestone) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewMilestone]) -> list[FeatureViewMilestone]:
        matched: list[FeatureViewMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_milestones(
    store: FeatureViewMilestoneStore,
    query: FeatureViewMilestoneQuery,
) -> list[FeatureViewMilestone]:
    return query.apply(store.list())


@dataclass
class FeatureViewMilestoneView:
    """How screens and exports show a feature view milestone."""

    code: str
    name: str
    approved: str
    notes_text: str
    floor_value: str
    channel_text: str
    status_label: str


def to_feature_view_milestone_view(item: FeatureViewMilestone) -> FeatureViewMilestoneView:
    return FeatureViewMilestoneView(
        code=truncate(item.code, 64),
        name=item.name,
        approved=f"{item.approved}",
        notes_text=item.notes,
        floor_value=format(item.floor_value, ".2f"),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_milestone_views(items: list[FeatureViewMilestone]) -> list[FeatureViewMilestoneView]:
    views: list[FeatureViewMilestoneView] = []
    for item in items:
        views.append(to_feature_view_milestone_view(item))
    return views


def sum_feature_view_milestone_view(view: FeatureViewMilestoneView) -> float:
    parsed_floor_value = float(view.floor_value)
    return parsed_floor_value


@dataclass
class FeatureViewMilestoneReport:
    """Totals of feature view milestones by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_feature_view_milestone_report(
    title: str,
    items: list[FeatureViewMilestone],
    clock: Clock,
) -> FeatureViewMilestoneReport:
    groups: dict[str, list[FeatureViewMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FeatureViewMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_feature_view_milestone_code(code: str) -> str:
    """Puts a feature view milestone code in its canonical FVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVM-"):
        return clean
    return f"FVM-{clean.replace(' ', '-')}"


def feature_view_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def feature_view_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def feature_view_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
