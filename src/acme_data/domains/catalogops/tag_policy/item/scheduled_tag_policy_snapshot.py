"""Scheduled tag policy snapshots: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledTagPolicySnapshotStatus(StrEnum):
    """Where a scheduled tag policy snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledTagPolicySnapshot:
    """A scheduled tag policy snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    archived: bool
    limit: int
    watermark: int
    dataset_id: str
    minimum: float
    status: ScheduledTagPolicySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTagPolicySnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTagPolicySnapshotStatus) -> bool:
        match self.status:
            case ScheduledTagPolicySnapshotStatus.NEW:
                return next_ == ScheduledTagPolicySnapshotStatus.DONE
            case ScheduledTagPolicySnapshotStatus.QUEUED:
                match next_:
                    case ScheduledTagPolicySnapshotStatus.RUNNING:
                        return True
                return False
            case ScheduledTagPolicySnapshotStatus.RUNNING:
                return next_ == ScheduledTagPolicySnapshotStatus.DONE or next_ == ScheduledTagPolicySnapshotStatus.FAILED
            case ScheduledTagPolicySnapshotStatus.DONE:
                match next_:
                    case ScheduledTagPolicySnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTagPolicySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled tag policy snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(self.minimum + float(self.limit), 2)

    def copy(self) -> ScheduledTagPolicySnapshot:
        return ScheduledTagPolicySnapshot(
            code=self.code,
            title=self.title,
            description=self.description,
            archived=self.archived,
            limit=self.limit,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_tag_policy_snapshot(code: str, title: str) -> ScheduledTagPolicySnapshot:
    """Starts a scheduled tag policy snapshot in status new."""
    return ScheduledTagPolicySnapshot(
        code=code,
        title=title,
        description="",
        archived=False,
        limit=0,
        watermark=0,
        dataset_id="",
        minimum=0.0,
        status=ScheduledTagPolicySnapshotStatus.NEW,
    )


class ScheduledTagPolicySnapshotRule(Protocol):
    """A rule a scheduled tag policy snapshot must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]: ...


@dataclass
class ScheduledTagPolicySnapshotDescriptionLengthRule:
    max_length: int

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTagPolicySnapshotMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTagPolicySnapshotRequiredTitleRule:
    message: str

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicySnapshotRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicySnapshotRequiredCodeRule:
    message: str

    def check(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTagPolicySnapshotValidator:
    """Runs every rule of a scheduled tag policy snapshot."""

    rules: list[ScheduledTagPolicySnapshotRule]

    def validate(self, item: ScheduledTagPolicySnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledTagPolicySnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTagPolicySnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_tag_policy_snapshot_validator() -> ScheduledTagPolicySnapshotValidator:
    return ScheduledTagPolicySnapshotValidator(
        rules=[ScheduledTagPolicySnapshotDescriptionLengthRule(max_length=64), ScheduledTagPolicySnapshotMinimumRangeRule(min=1.1, max=3442.7), ScheduledTagPolicySnapshotRequiredTitleRule(message="scheduled tag policy snapshot needs an entry"), ScheduledTagPolicySnapshotRequiredDescriptionRule(message="scheduled tag policy snapshot needs an entry"), ScheduledTagPolicySnapshotRequiredCodeRule(message="scheduled tag policy snapshot needs a value")],
    )


class ScheduledTagPolicySnapshotStore(Protocol):
    """Keeps scheduled tag policy snapshots by code."""

    def find(self, code: str) -> ScheduledTagPolicySnapshot | None: ...

    def save(self, item: ScheduledTagPolicySnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTagPolicySnapshot]: ...


@dataclass
class MemoryScheduledTagPolicySnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTagPolicySnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledTagPolicySnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTagPolicySnapshot) -> None:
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

    def list(self) -> list[ScheduledTagPolicySnapshot]:
        out: list[ScheduledTagPolicySnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_tag_policy_snapshot_store() -> ScheduledTagPolicySnapshotStore:
    return MemoryScheduledTagPolicySnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledTagPolicySnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTagPolicySnapshotStore
    entries: dict[str, ScheduledTagPolicySnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTagPolicySnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTagPolicySnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTagPolicySnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTagPolicySnapshot]:
        return self.inner.list()


def new_cached_scheduled_tag_policy_snapshot_store(
    inner: MemoryScheduledTagPolicySnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTagPolicySnapshotStore:
    return CachedScheduledTagPolicySnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTagPolicySnapshotQuery:
    """Selects scheduled tag policy snapshots. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTagPolicySnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTagPolicySnapshot]) -> list[ScheduledTagPolicySnapshot]:
        matched: list[ScheduledTagPolicySnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_tag_policy_snapshots(
    store: ScheduledTagPolicySnapshotStore,
    query: ScheduledTagPolicySnapshotQuery,
) -> list[ScheduledTagPolicySnapshot]:
    return query.apply(store.list())


@dataclass
class ScheduledTagPolicySnapshotView:
    """How screens and exports show a scheduled tag policy snapshot."""

    code: str
    title: str
    description: str
    archived: str
    limit: str
    watermark: str
    dataset_id_text: str
    minimum: str
    status_label: str


def to_scheduled_tag_policy_snapshot_view(item: ScheduledTagPolicySnapshot) -> ScheduledTagPolicySnapshotView:
    return ScheduledTagPolicySnapshotView(
        code=item.code,
        title=truncate(item.title, 40),
        description=item.description,
        archived=f"{item.archived}",
        limit=str(item.limit),
        watermark=str(item.watermark),
        dataset_id_text=item.dataset_id,
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_tag_policy_snapshot_views(
    items: list[ScheduledTagPolicySnapshot],
) -> list[ScheduledTagPolicySnapshotView]:
    views: list[ScheduledTagPolicySnapshotView] = []
    for item in items:
        views.append(to_scheduled_tag_policy_snapshot_view(item))
    return views


def sum_scheduled_tag_policy_snapshot_view(view: ScheduledTagPolicySnapshotView) -> float:
    parsed_limit = int(view.limit)
    parsed_watermark = int(view.watermark)
    parsed_minimum = float(view.minimum)
    return float(parsed_limit) + float(parsed_watermark) + parsed_minimum


@dataclass
class ScheduledTagPolicySnapshotWorkflow:
    """Moves scheduled tag policy snapshots through their life cycle and keeps a journal of what it did."""

    store: ScheduledTagPolicySnapshotStore
    validator: ScheduledTagPolicySnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled tag policy snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledTagPolicySnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled tag policy snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledTagPolicySnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_scheduled_tag_policy_snapshot_workflow(
    store: ScheduledTagPolicySnapshotStore,
    clock: Clock,
) -> ScheduledTagPolicySnapshotWorkflow:
    return ScheduledTagPolicySnapshotWorkflow(
        store=store,
        validator=default_scheduled_tag_policy_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_tag_policy_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_tag_policy_snapshot(score: float) -> str:
    """Names the band a scheduled tag policy snapshot score falls in."""
    if score < 4.6:
        return "medium"
    if score < 56.5:
        return "watch"
    if score < 63.9:
        return "minimal"
    if score < 82.2:
        return "high"
    return "critical"


def merge_scheduled_tag_policy_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_tag_policy_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
