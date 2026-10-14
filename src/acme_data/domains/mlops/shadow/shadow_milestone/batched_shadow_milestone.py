"""Batched shadow milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedShadowMilestoneStatus(StrEnum):
    """Where a batched shadow milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedShadowMilestone:
    """A batched shadow milestone as the shadow team keeps it."""

    code: str
    name: str
    dataset_id: str
    feature_name: str
    tags: list[str]
    channel: str
    segment: str
    starts_at: int
    status: BatchedShadowMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedShadowMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedShadowMilestoneStatus) -> bool:
        match self.status:
            case BatchedShadowMilestoneStatus.DRAFT:
                match next_:
                    case BatchedShadowMilestoneStatus.CLOSED:
                        return True
                return False
            case BatchedShadowMilestoneStatus.PENDING:
                match next_:
                    case BatchedShadowMilestoneStatus.SUSPENDED:
                        return True
                return False
            case BatchedShadowMilestoneStatus.ACTIVE:
                match next_:
                    case BatchedShadowMilestoneStatus.SUSPENDED | BatchedShadowMilestoneStatus.CLOSED:
                        return True
                return False
            case BatchedShadowMilestoneStatus.SUSPENDED:
                return next_ == BatchedShadowMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: BatchedShadowMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched shadow milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'batched shadow milestone'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> BatchedShadowMilestone:
        return BatchedShadowMilestone(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            tags=self.tags,
            channel=self.channel,
            segment=self.segment,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_shadow_milestone(code: str, name: str) -> BatchedShadowMilestone:
    """Starts a batched shadow milestone in status draft."""
    return BatchedShadowMilestone(
        code=code,
        name=name,
        dataset_id="",
        feature_name="",
        tags=[],
        channel="",
        segment="",
        starts_at=0,
        status=BatchedShadowMilestoneStatus.DRAFT,
    )


class BatchedShadowMilestoneRule(Protocol):
    """A rule a batched shadow milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedShadowMilestone) -> list[str]: ...


@dataclass
class BatchedShadowMilestoneRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedShadowMilestone) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedShadowMilestoneTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedShadowMilestone) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedShadowMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedShadowMilestone) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class BatchedShadowMilestoneValidator:
    """Runs every rule of a batched shadow milestone."""

    rules: list[BatchedShadowMilestoneRule]

    def validate(self, item: BatchedShadowMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedShadowMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedShadowMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_shadow_milestone_validator() -> BatchedShadowMilestoneValidator:
    return BatchedShadowMilestoneValidator(
        rules=[BatchedShadowMilestoneRequiredDatasetIdRule(message="batched shadow milestone needs this field"), BatchedShadowMilestoneTagsLimitRule(max_count=3600, banned=["default"]), BatchedShadowMilestoneStartsAtRangeRule(min=64, max=80)],
    )


class BatchedShadowMilestoneStore(Protocol):
    """Keeps batched shadow milestones by code."""

    def find(self, code: str) -> BatchedShadowMilestone | None: ...

    def save(self, item: BatchedShadowMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedShadowMilestone]: ...


@dataclass
class MemoryBatchedShadowMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedShadowMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedShadowMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedShadowMilestone) -> None:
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

    def list(self) -> list[BatchedShadowMilestone]:
        out: list[BatchedShadowMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_shadow_milestone_store() -> BatchedShadowMilestoneStore:
    return MemoryBatchedShadowMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedShadowMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedShadowMilestoneStore
    entries: dict[str, BatchedShadowMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedShadowMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedShadowMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedShadowMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedShadowMilestone]:
        return self.inner.list()


def new_cached_batched_shadow_milestone_store(
    inner: MemoryBatchedShadowMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedShadowMilestoneStore:
    return CachedBatchedShadowMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedShadowMilestoneQuery:
    """Selects batched shadow milestones. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedShadowMilestone) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedShadowMilestone]) -> list[BatchedShadowMilestone]:
        matched: list[BatchedShadowMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_shadow_milestones(
    store: BatchedShadowMilestoneStore,
    query: BatchedShadowMilestoneQuery,
) -> list[BatchedShadowMilestone]:
    return query.apply(store.list())


@dataclass
class BatchedShadowMilestoneView:
    """How screens and exports show a batched shadow milestone."""

    code: str
    name: str
    dataset_id: str
    feature_name: str
    channel: str
    segment_text: str
    starts_at: str
    status_label: str


def to_batched_shadow_milestone_view(item: BatchedShadowMilestone) -> BatchedShadowMilestoneView:
    return BatchedShadowMilestoneView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 40),
        dataset_id=truncate(item.dataset_id, 40),
        feature_name=truncate(item.feature_name, 120),
        channel=item.channel,
        segment_text=truncate(item.segment, 40),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_shadow_milestone_views(items: list[BatchedShadowMilestone]) -> list[BatchedShadowMilestoneView]:
    views: list[BatchedShadowMilestoneView] = []
    for item in items:
        views.append(to_batched_shadow_milestone_view(item))
    return views


def sum_batched_shadow_milestone_view(view: BatchedShadowMilestoneView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class BatchedShadowMilestoneReport:
    """Totals of batched shadow milestones by channel."""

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


def build_batched_shadow_milestone_report(
    title: str,
    items: list[BatchedShadowMilestone],
    clock: Clock,
) -> BatchedShadowMilestoneReport:
    groups: dict[str, list[BatchedShadowMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedShadowMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedShadowMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedShadowMilestoneService:
    """Moves batched shadow milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedShadowMilestoneStore
    validator: BatchedShadowMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedShadowMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched shadow milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedShadowMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_shadow_milestone_service(
    store: BatchedShadowMilestoneStore,
    clock: Clock,
) -> BatchedShadowMilestoneService:
    return BatchedShadowMilestoneService(
        store=store,
        validator=default_batched_shadow_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_batched_shadow_milestone(score: float) -> str:
    """Names the band a batched shadow milestone score falls in."""
    if score < 14.1:
        return "high"
    if score < 41.9:
        return "minimal"
    if score < 93.4:
        return "ok"
    return "medium"


def batched_shadow_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30580.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30580.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_shadow_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
