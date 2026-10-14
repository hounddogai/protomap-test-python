"""Access request milestones: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestMilestoneStatus(StrEnum):
    """Where a access request milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestMilestone:
    """The record of a access request milestone and its current status."""

    code: str
    title: str
    contact_email: str
    column: str
    owner_team: str
    owner_id: str
    segment: str
    source: str
    score: float
    status: AccessRequestMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestMilestoneStatus) -> bool:
        match self.status:
            case AccessRequestMilestoneStatus.PLANNED:
                match next_:
                    case AccessRequestMilestoneStatus.SCHEDULED | AccessRequestMilestoneStatus.CANCELLED:
                        return True
                return False
            case AccessRequestMilestoneStatus.SCHEDULED:
                return next_ == AccessRequestMilestoneStatus.COMPLETED
            case AccessRequestMilestoneStatus.IN_PROGRESS:
                return next_ == AccessRequestMilestoneStatus.COMPLETED or next_ == AccessRequestMilestoneStatus.CANCELLED
            case AccessRequestMilestoneStatus.COMPLETED:
                return next_ == AccessRequestMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AccessRequestMilestone:
        return AccessRequestMilestone(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            column=self.column,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            segment=self.segment,
            source=self.source,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_access_request_milestone(code: str, title: str) -> AccessRequestMilestone:
    """Starts a access request milestone in status planned."""
    return AccessRequestMilestone(
        code=code,
        title=title,
        contact_email="",
        column="",
        owner_team="",
        owner_id="",
        segment="",
        source="",
        score=0.0,
        status=AccessRequestMilestoneStatus.PLANNED,
    )


class AccessRequestMilestoneStore(Protocol):
    """Keeps access request milestones by code."""

    def find(self, code: str) -> AccessRequestMilestone | None: ...

    def save(self, item: AccessRequestMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestMilestone]: ...


@dataclass
class MemoryAccessRequestMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestMilestone]
    order: list[str]

    def find(self, code: str) -> AccessRequestMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestMilestone) -> None:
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

    def list(self) -> list[AccessRequestMilestone]:
        out: list[AccessRequestMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_milestone_store() -> AccessRequestMilestoneStore:
    return MemoryAccessRequestMilestoneStore(items={}, order=[])


@dataclass
class CachedAccessRequestMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestMilestoneStore
    entries: dict[str, AccessRequestMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestMilestone]:
        return self.inner.list()


def new_cached_access_request_milestone_store(
    inner: MemoryAccessRequestMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestMilestoneStore:
    return CachedAccessRequestMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestMilestoneQuery:
    """Selects access request milestones. Empty fields match all."""

    owner_team: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestMilestone]) -> list[AccessRequestMilestone]:
        matched: list[AccessRequestMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_milestones(
    store: AccessRequestMilestoneStore,
    query: AccessRequestMilestoneQuery,
) -> list[AccessRequestMilestone]:
    return query.apply(store.list())


@dataclass
class AccessRequestMilestoneView:
    """How screens and exports show a access request milestone."""

    code_text: str
    title: str
    contact_email: str
    column_text: str
    owner_team_text: str
    owner_id_text: str
    segment_text: str
    source: str
    score: str
    status_label: str


def to_access_request_milestone_view(item: AccessRequestMilestone) -> AccessRequestMilestoneView:
    return AccessRequestMilestoneView(
        code_text=truncate(item.code, 64),
        title=item.title,
        contact_email=truncate(item.contact_email, 80),
        column_text=item.column,
        owner_team_text=item.owner_team,
        owner_id_text=truncate(item.owner_id, 64),
        segment_text=item.segment,
        source=item.source,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_milestone_views(items: list[AccessRequestMilestone]) -> list[AccessRequestMilestoneView]:
    views: list[AccessRequestMilestoneView] = []
    for item in items:
        views.append(to_access_request_milestone_view(item))
    return views


def sum_access_request_milestone_view(view: AccessRequestMilestoneView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class AccessRequestMilestoneReport:
    """Totals of access request milestones by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_access_request_milestone_report(
    title: str,
    items: list[AccessRequestMilestone],
    clock: Clock,
) -> AccessRequestMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_access_request_milestone_code(code: str) -> str:
    """Puts a access request milestone code in its canonical ARM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARM-"):
        return clean
    return f"ARM-{clean.replace(' ', '-')}"


def access_request_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_access_request_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_access_request_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
