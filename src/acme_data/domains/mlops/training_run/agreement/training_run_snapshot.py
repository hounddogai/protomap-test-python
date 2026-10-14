"""Training run snapshots: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.reservation.rollback_milestone import (
    RollbackMilestone,
    classify_rollback_milestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunSnapshotStatus(StrEnum):
    """Where a training run snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TrainingRunSnapshot:
    """One training run snapshot, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    visible: bool
    unit: str
    ratio: float
    category: str
    margin: float
    partition: str
    budget: float
    status: TrainingRunSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunSnapshotStatus) -> bool:
        match self.status:
            case TrainingRunSnapshotStatus.DRAFT:
                return next_ == TrainingRunSnapshotStatus.ACTIVE
            case TrainingRunSnapshotStatus.PENDING:
                return next_ == TrainingRunSnapshotStatus.ACTIVE or next_ == TrainingRunSnapshotStatus.CLOSED
            case TrainingRunSnapshotStatus.ACTIVE:
                match next_:
                    case TrainingRunSnapshotStatus.CLOSED:
                        return True
                return False
            case TrainingRunSnapshotStatus.SUSPENDED:
                match next_:
                    case TrainingRunSnapshotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(self.budget - self.margin, 2)

    def copy(self) -> TrainingRunSnapshot:
        return TrainingRunSnapshot(
            code=self.code,
            title=self.title,
            weight=self.weight,
            visible=self.visible,
            unit=self.unit,
            ratio=self.ratio,
            category=self.category,
            margin=self.margin,
            partition=self.partition,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_training_run_snapshot(code: str, title: str) -> TrainingRunSnapshot:
    """Starts a training run snapshot in status draft."""
    return TrainingRunSnapshot(
        code=code,
        title=title,
        weight=0.0,
        visible=False,
        unit="",
        ratio=0.0,
        category="",
        margin=0.0,
        partition="",
        budget=0.0,
        status=TrainingRunSnapshotStatus.DRAFT,
    )


class TrainingRunSnapshotRule(Protocol):
    """A rule a training run snapshot must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunSnapshot) -> list[str]: ...


@dataclass
class TrainingRunSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunSnapshotCategoryLengthRule:
    max_length: int

    def check(self, item: TrainingRunSnapshot) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunSnapshotRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunSnapshotVisibleGuardRule:
    limit: float

    def check(self, item: TrainingRunSnapshot) -> list[str]:
        if item.visible and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while visible"]
        return []


@dataclass
class TrainingRunSnapshotValidator:
    """Runs every rule of a training run snapshot."""

    rules: list[TrainingRunSnapshotRule]

    def validate(self, item: TrainingRunSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_snapshot_validator() -> TrainingRunSnapshotValidator:
    return TrainingRunSnapshotValidator(
        rules=[TrainingRunSnapshotCodePrefixRule(prefix="X"), TrainingRunSnapshotCodeLengthRule(max_length=32), TrainingRunSnapshotCategoryLengthRule(max_length=80), TrainingRunSnapshotRequiredCodeRule(message="training run snapshot needs this field"), TrainingRunSnapshotVisibleGuardRule(limit=6.7)],
    )


class TrainingRunSnapshotStore(Protocol):
    """Keeps training run snapshots by code."""

    def find(self, code: str) -> TrainingRunSnapshot | None: ...

    def save(self, item: TrainingRunSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunSnapshot]: ...


@dataclass
class MemoryTrainingRunSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunSnapshot]
    order: list[str]

    def find(self, code: str) -> TrainingRunSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunSnapshot) -> None:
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

    def list(self) -> list[TrainingRunSnapshot]:
        out: list[TrainingRunSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_snapshot_store() -> TrainingRunSnapshotStore:
    return MemoryTrainingRunSnapshotStore(items={}, order=[])


@dataclass
class CachedTrainingRunSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunSnapshotStore
    entries: dict[str, TrainingRunSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunSnapshot]:
        return self.inner.list()


def new_cached_training_run_snapshot_store(
    inner: MemoryTrainingRunSnapshotStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunSnapshotStore:
    return CachedTrainingRunSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunSnapshotQuery:
    """Selects training run snapshots. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunSnapshot) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunSnapshot]) -> list[TrainingRunSnapshot]:
        matched: list[TrainingRunSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_snapshots(
    store: TrainingRunSnapshotStore,
    query: TrainingRunSnapshotQuery,
) -> list[TrainingRunSnapshot]:
    return query.apply(store.list())


@dataclass
class TrainingRunSnapshotView:
    """How screens and exports show a training run snapshot."""

    code: str
    title: str
    weight: str
    visible: str
    unit: str
    ratio: str
    category: str
    margin: str
    partition_text: str
    budget_text: str
    status_label: str


def to_training_run_snapshot_view(item: TrainingRunSnapshot) -> TrainingRunSnapshotView:
    return TrainingRunSnapshotView(
        code=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        visible=f"{item.visible}",
        unit=item.unit,
        ratio=format(item.ratio, ".2f"),
        category=item.category,
        margin=format(item.margin, ".2f"),
        partition_text=item.partition,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_snapshot_views(items: list[TrainingRunSnapshot]) -> list[TrainingRunSnapshotView]:
    views: list[TrainingRunSnapshotView] = []
    for item in items:
        views.append(to_training_run_snapshot_view(item))
    return views


def sum_training_run_snapshot_view(view: TrainingRunSnapshotView) -> float:
    parsed_weight = float(view.weight)
    parsed_ratio = float(view.ratio)
    parsed_margin = float(view.margin)
    return parsed_weight + parsed_ratio + parsed_margin


@dataclass
class TrainingRunSnapshotReport:
    """Totals of training run snapshots by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_training_run_snapshot_report(
    title: str,
    items: list[TrainingRunSnapshot],
    clock: Clock,
) -> TrainingRunSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunSnapshotService:
    """Moves training run snapshots through their life cycle and keeps a journal of what it did."""

    store: TrainingRunSnapshotStore
    validator: TrainingRunSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunSnapshotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunSnapshotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_training_run_snapshot_service(store: TrainingRunSnapshotStore, clock: Clock) -> TrainingRunSnapshotService:
    return TrainingRunSnapshotService(
        store=store,
        validator=default_training_run_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def training_run_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_training_run_snapshot_code(code: str) -> str:
    """Puts a training run snapshot code in its canonical TRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRS-"):
        return clean
    return f"TRS-{clean.replace(' ', '-')}"


def training_run_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_milestones_for_snapshot(items: list[RollbackMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_training_run_snapshots_from_milestone(items: list[RollbackMilestone]) -> list[TrainingRunSnapshot]:
    out: list[TrainingRunSnapshot] = []
    for item in items:
        derived = new_training_run_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_training_run_snapshot(item: TrainingRunSnapshot) -> str:
    return classify_rollback_milestone(item.weighted_volume())
