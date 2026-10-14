"""Snapshot drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SnapshotDraftStatus(StrEnum):
    """Where a snapshot draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SnapshotDraft:
    """A snapshot draft as the snapshot team keeps it."""

    code: str
    label: str
    accuracy: float
    country: str
    archived: bool
    sequence: int
    limit: int
    starts_at: int
    owner_id: str
    status: SnapshotDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SnapshotDraftStatus) -> bool:
        match self.status:
            case SnapshotDraftStatus.NEW:
                return next_ == SnapshotDraftStatus.DONE
            case SnapshotDraftStatus.QUEUED:
                match next_:
                    case SnapshotDraftStatus.DONE:
                        return True
                return False
            case SnapshotDraftStatus.RUNNING:
                return next_ == SnapshotDraftStatus.DONE or next_ == SnapshotDraftStatus.FAILED
            case SnapshotDraftStatus.DONE:
                match next_:
                    case SnapshotDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'snapshot draft'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.starts_at) * float(self.sequence), 2)

    def copy(self) -> SnapshotDraft:
        return SnapshotDraft(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            country=self.country,
            archived=self.archived,
            sequence=self.sequence,
            limit=self.limit,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_snapshot_draft(code: str, label: str) -> SnapshotDraft:
    """Starts a snapshot draft in status new."""
    return SnapshotDraft(
        code=code,
        label=label,
        accuracy=0.0,
        country="",
        archived=False,
        sequence=0,
        limit=0,
        starts_at=0,
        owner_id="",
        status=SnapshotDraftStatus.NEW,
    )


class SnapshotDraftRule(Protocol):
    """A rule a snapshot draft must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotDraft) -> list[str]: ...


@dataclass
class SnapshotDraftLimitRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotDraft) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class SnapshotDraftCountryLengthRule:
    max_length: int

    def check(self, item: SnapshotDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotDraftStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotDraft) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class SnapshotDraftArchivedGuardRule:
    limit: float

    def check(self, item: SnapshotDraft) -> list[str]:
        if item.archived and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while archived"]
        return []


@dataclass
class SnapshotDraftValidator:
    """Runs every rule of a snapshot draft."""

    rules: list[SnapshotDraftRule]

    def validate(self, item: SnapshotDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_draft_validator() -> SnapshotDraftValidator:
    return SnapshotDraftValidator(
        rules=[SnapshotDraftLimitRangeRule(min=64, max=80), SnapshotDraftCountryLengthRule(max_length=64), SnapshotDraftStartsAtRangeRule(min=255, max=86400), SnapshotDraftArchivedGuardRule(limit=8.7)],
    )


class SnapshotDraftStore(Protocol):
    """Keeps snapshot drafts by code."""

    def find(self, code: str) -> SnapshotDraft | None: ...

    def save(self, item: SnapshotDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotDraft]: ...


@dataclass
class MemorySnapshotDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotDraft]
    order: list[str]

    def find(self, code: str) -> SnapshotDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotDraft) -> None:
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

    def list(self) -> list[SnapshotDraft]:
        out: list[SnapshotDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_draft_store() -> SnapshotDraftStore:
    return MemorySnapshotDraftStore(items={}, order=[])


@dataclass
class CachedSnapshotDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotDraftStore
    entries: dict[str, SnapshotDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotDraft]:
        return self.inner.list()


def new_cached_snapshot_draft_store(inner: MemorySnapshotDraftStore, ttl: int, clock: Clock) -> SnapshotDraftStore:
    return CachedSnapshotDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotDraftQuery:
    """Selects snapshot drafts. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotDraft]) -> list[SnapshotDraft]:
        matched: list[SnapshotDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_drafts(store: SnapshotDraftStore, query: SnapshotDraftQuery) -> list[SnapshotDraft]:
    return query.apply(store.list())


@dataclass
class SnapshotDraftView:
    """How screens and exports show a snapshot draft."""

    code: str
    label_text: str
    accuracy: str
    country: str
    archived: str
    sequence: str
    limit: str
    starts_at: str
    owner_id: str
    status_label: str


def to_snapshot_draft_view(item: SnapshotDraft) -> SnapshotDraftView:
    return SnapshotDraftView(
        code=truncate(item.code, 120),
        label_text=item.label,
        accuracy=format(item.accuracy, ".2f"),
        country=truncate(item.country, 64),
        archived=f"{item.archived}",
        sequence=str(item.sequence),
        limit=str(item.limit),
        starts_at=str(item.starts_at),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_draft_views(items: list[SnapshotDraft]) -> list[SnapshotDraftView]:
    views: list[SnapshotDraftView] = []
    for item in items:
        views.append(to_snapshot_draft_view(item))
    return views


def sum_snapshot_draft_view(view: SnapshotDraftView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_sequence = int(view.sequence)
    parsed_limit = int(view.limit)
    return parsed_accuracy + float(parsed_sequence) + float(parsed_limit)


@dataclass
class SnapshotDraftWorkflow:
    """Moves snapshot drafts through their life cycle and keeps a journal of what it did."""

    store: SnapshotDraftStore
    validator: SnapshotDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_snapshot_draft_workflow(store: SnapshotDraftStore, clock: Clock) -> SnapshotDraftWorkflow:
    return SnapshotDraftWorkflow(store=store, validator=default_snapshot_draft_validator(), clock=clock, journal=[])


def classify_snapshot_draft(score: float) -> str:
    """Names the band a snapshot draft score falls in."""
    if score < 27.5:
        return "watch"
    if score < 44.3:
        return "low"
    return "critical"


def merge_snapshot_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_snapshot_draft_code(code: str) -> str:
    """Puts a snapshot draft code in its canonical SD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SD-"):
        return clean
    return f"SD-{clean.replace(' ', '-')}"
