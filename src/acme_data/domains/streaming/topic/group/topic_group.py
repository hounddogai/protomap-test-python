"""Topic groups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicGroupStatus(StrEnum):
    """Where a topic group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TopicGroup:
    """One topic group, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    priority: int
    budget: float
    score: float
    created_at: int
    region: str
    approved: bool
    label: str
    status: TopicGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TopicGroupStatus) -> bool:
        match self.status:
            case TopicGroupStatus.OPEN:
                return next_ == TopicGroupStatus.ARCHIVED
            case TopicGroupStatus.IN_REVIEW:
                match next_:
                    case TopicGroupStatus.RESOLVED | TopicGroupStatus.REOPENED:
                        return True
                return False
            case TopicGroupStatus.RESOLVED:
                return next_ == TopicGroupStatus.REOPENED or next_ == TopicGroupStatus.ARCHIVED
            case TopicGroupStatus.REOPENED:
                return next_ == TopicGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: TopicGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_volume(self) -> float:
        return round(float(self.created_at) + self.score, 2)

    def copy(self) -> TopicGroup:
        return TopicGroup(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            priority=self.priority,
            budget=self.budget,
            score=self.score,
            created_at=self.created_at,
            region=self.region,
            approved=self.approved,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_topic_group(code: str, title: str) -> TopicGroup:
    """Starts a topic group in status open."""
    return TopicGroup(
        code=code,
        title=title,
        checksum="",
        priority=0,
        budget=0.0,
        score=0.0,
        created_at=0,
        region="",
        approved=False,
        label="",
        status=TopicGroupStatus.OPEN,
    )


class TopicGroupRule(Protocol):
    """A rule a topic group must pass. Check returns its problems, or none."""

    def check(self, item: TopicGroup) -> list[str]: ...


@dataclass
class TopicGroupApprovedGuardRule:
    limit: int

    def check(self, item: TopicGroup) -> list[str]:
        if item.approved and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while approved"]
        return []


@dataclass
class TopicGroupCodeLengthRule:
    max_length: int

    def check(self, item: TopicGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicGroupRegionLengthRule:
    max_length: int

    def check(self, item: TopicGroup) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicGroupRequiredRegionRule:
    message: str

    def check(self, item: TopicGroup) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicGroupValidator:
    """Runs every rule of a topic group."""

    rules: list[TopicGroupRule]

    def validate(self, item: TopicGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_group_validator() -> TopicGroupValidator:
    return TopicGroupValidator(
        rules=[TopicGroupApprovedGuardRule(limit=1000), TopicGroupCodeLengthRule(max_length=80), TopicGroupRegionLengthRule(max_length=32), TopicGroupRequiredRegionRule(message="topic group needs a value")],
    )


class TopicGroupStore(Protocol):
    """Keeps topic groups by code."""

    def find(self, code: str) -> TopicGroup | None: ...

    def save(self, item: TopicGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicGroup]: ...


@dataclass
class MemoryTopicGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicGroup]
    order: list[str]

    def find(self, code: str) -> TopicGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicGroup) -> None:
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

    def list(self) -> list[TopicGroup]:
        out: list[TopicGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_group_store() -> TopicGroupStore:
    return MemoryTopicGroupStore(items={}, order=[])


@dataclass
class CachedTopicGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicGroupStore
    entries: dict[str, TopicGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicGroup]:
        return self.inner.list()


def new_cached_topic_group_store(inner: MemoryTopicGroupStore, ttl: int, clock: Clock) -> TopicGroupStore:
    return CachedTopicGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicGroupQuery:
    """Selects topic groups. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicGroup) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicGroup]) -> list[TopicGroup]:
        matched: list[TopicGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_groups(store: TopicGroupStore, query: TopicGroupQuery) -> list[TopicGroup]:
    return query.apply(store.list())


@dataclass
class TopicGroupView:
    """How screens and exports show a topic group."""

    code_text: str
    title: str
    checksum: str
    priority_text: str
    budget_text: str
    score: str
    created_at: str
    region: str
    approved_text: str
    label: str
    status_label: str


def to_topic_group_view(item: TopicGroup) -> TopicGroupView:
    return TopicGroupView(
        code_text=item.code,
        title=item.title,
        checksum=item.checksum,
        priority_text=str(item.priority),
        budget_text=format(item.budget, ".2f"),
        score=format(item.score, ".2f"),
        created_at=str(item.created_at),
        region=item.region,
        approved_text=f"{item.approved}",
        label=truncate(item.label, 40),
        status_label=f"{item.status}".upper(),
    )


def to_topic_group_views(items: list[TopicGroup]) -> list[TopicGroupView]:
    views: list[TopicGroupView] = []
    for item in items:
        views.append(to_topic_group_view(item))
    return views


def sum_topic_group_view(view: TopicGroupView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_budget = float(view.budget_text)
    parsed_score = float(view.score)
    return float(parsed_priority) + parsed_budget + parsed_score


@dataclass
class TopicGroupReport:
    """Totals of topic groups by region."""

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


def build_topic_group_report(title: str, items: list[TopicGroup], clock: Clock) -> TopicGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TopicGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_topic_group(score: float) -> str:
    """Names the band a topic group score falls in."""
    if score < 32.8:
        return "elevated"
    if score < 44.0:
        return "minimal"
    if score < 45.1:
        return "low"
    if score < 46.1:
        return "ok"
    return "critical"
