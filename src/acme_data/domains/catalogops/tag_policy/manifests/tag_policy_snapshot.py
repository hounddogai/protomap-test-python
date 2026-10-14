"""Tag policy snapshots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TagPolicySnapshotStatus(StrEnum):
    """Where a tag policy snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicySnapshot:
    """The record of a tag policy snapshot and its current status."""

    code: str
    label: str
    threshold: float
    margin: float
    drift: float
    description: str
    pinned: bool
    expires_at: int
    status: TagPolicySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicySnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicySnapshotStatus) -> bool:
        match self.status:
            case TagPolicySnapshotStatus.PLANNED:
                return next_ == TagPolicySnapshotStatus.IN_PROGRESS or next_ == TagPolicySnapshotStatus.COMPLETED
            case TagPolicySnapshotStatus.SCHEDULED:
                return next_ == TagPolicySnapshotStatus.CANCELLED
            case TagPolicySnapshotStatus.IN_PROGRESS:
                return next_ == TagPolicySnapshotStatus.CANCELLED
            case TagPolicySnapshotStatus.COMPLETED:
                return next_ == TagPolicySnapshotStatus.CANCELLED
        return False

    def move_to(self, next_: TagPolicySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(self.threshold - self.margin, 2)

    def copy(self) -> TagPolicySnapshot:
        return TagPolicySnapshot(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            margin=self.margin,
            drift=self.drift,
            description=self.description,
            pinned=self.pinned,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_snapshot(code: str, label: str) -> TagPolicySnapshot:
    """Starts a tag policy snapshot in status planned."""
    return TagPolicySnapshot(
        code=code,
        label=label,
        threshold=0.0,
        margin=0.0,
        drift=0.0,
        description="",
        pinned=False,
        expires_at=0,
        status=TagPolicySnapshotStatus.PLANNED,
    )


class TagPolicySnapshotRule(Protocol):
    """A rule a tag policy snapshot must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicySnapshot) -> list[str]: ...


@dataclass
class TagPolicySnapshotDescriptionLengthRule:
    max_length: int

    def check(self, item: TagPolicySnapshot) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicySnapshot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicySnapshotRequiredLabelRule:
    message: str

    def check(self, item: TagPolicySnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicySnapshotCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicySnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySnapshotAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: TagPolicySnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is above maximum"]
        return []


@dataclass
class TagPolicySnapshotValidator:
    """Runs every rule of a tag policy snapshot."""

    rules: list[TagPolicySnapshotRule]

    def validate(self, item: TagPolicySnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicySnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicySnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_snapshot_validator() -> TagPolicySnapshotValidator:
    return TagPolicySnapshotValidator(
        rules=[TagPolicySnapshotDescriptionLengthRule(max_length=16), TagPolicySnapshotMarginRangeRule(min=1.7, max=3903.0), TagPolicySnapshotRequiredLabelRule(message="tag policy snapshot needs an entry"), TagPolicySnapshotCodeLengthRule(max_length=16), TagPolicySnapshotAllowedDescriptionRule(allowed=[])],
    )


class TagPolicySnapshotStore(Protocol):
    """Keeps tag policy snapshots by code."""

    def find(self, code: str) -> TagPolicySnapshot | None: ...

    def save(self, item: TagPolicySnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicySnapshot]: ...


@dataclass
class MemoryTagPolicySnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicySnapshot]
    order: list[str]

    def find(self, code: str) -> TagPolicySnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicySnapshot) -> None:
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

    def list(self) -> list[TagPolicySnapshot]:
        out: list[TagPolicySnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_snapshot_store() -> TagPolicySnapshotStore:
    return MemoryTagPolicySnapshotStore(items={}, order=[])


@dataclass
class CachedTagPolicySnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicySnapshotStore
    entries: dict[str, TagPolicySnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicySnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicySnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicySnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicySnapshot]:
        return self.inner.list()


def new_cached_tag_policy_snapshot_store(
    inner: MemoryTagPolicySnapshotStore,
    ttl: int,
    clock: Clock,
) -> TagPolicySnapshotStore:
    return CachedTagPolicySnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicySnapshotQuery:
    """Selects tag policy snapshots. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicySnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicySnapshot]) -> list[TagPolicySnapshot]:
        matched: list[TagPolicySnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_snapshots(
    store: TagPolicySnapshotStore,
    query: TagPolicySnapshotQuery,
) -> list[TagPolicySnapshot]:
    return query.apply(store.list())


@dataclass
class TagPolicySnapshotReport:
    """Totals of tag policy snapshots by label."""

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


def build_tag_policy_snapshot_report(
    title: str,
    items: list[TagPolicySnapshot],
    clock: Clock,
) -> TagPolicySnapshotReport:
    groups: dict[str, list[TagPolicySnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicySnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return TagPolicySnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicySnapshotCoordinator:
    """Moves tag policy snapshots through their life cycle and keeps a journal of what it did."""

    store: TagPolicySnapshotStore
    validator: TagPolicySnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicySnapshotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicySnapshotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_snapshot_coordinator(
    store: TagPolicySnapshotStore,
    clock: Clock,
) -> TagPolicySnapshotCoordinator:
    return TagPolicySnapshotCoordinator(
        store=store,
        validator=default_tag_policy_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tag_policy_snapshot(score: float) -> str:
    """Names the band a tag policy snapshot score falls in."""
    if score < 6.2:
        return "critical"
    if score < 8.8:
        return "elevated"
    if score < 24.3:
        return "watch"
    if score < 30.4:
        return "minimal"
    return "medium"
