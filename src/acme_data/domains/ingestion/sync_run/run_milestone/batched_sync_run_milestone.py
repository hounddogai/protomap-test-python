"""Batched sync run milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedSyncRunMilestoneStatus(StrEnum):
    """Where a batched sync run milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedSyncRunMilestone:
    """One batched sync run milestone, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    null_ratio: float
    name: str
    locale: str
    status: BatchedSyncRunMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSyncRunMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedSyncRunMilestoneStatus) -> bool:
        match self.status:
            case BatchedSyncRunMilestoneStatus.NEW:
                match next_:
                    case BatchedSyncRunMilestoneStatus.RUNNING:
                        return True
                return False
            case BatchedSyncRunMilestoneStatus.QUEUED:
                match next_:
                    case BatchedSyncRunMilestoneStatus.RUNNING | BatchedSyncRunMilestoneStatus.FAILED:
                        return True
                return False
            case BatchedSyncRunMilestoneStatus.RUNNING:
                match next_:
                    case BatchedSyncRunMilestoneStatus.DONE | BatchedSyncRunMilestoneStatus.FAILED:
                        return True
                return False
            case BatchedSyncRunMilestoneStatus.DONE:
                return next_ == BatchedSyncRunMilestoneStatus.FAILED
        return False

    def move_to(self, next_: BatchedSyncRunMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched sync run milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> BatchedSyncRunMilestone:
        return BatchedSyncRunMilestone(
            code=self.code,
            label=self.label,
            phone=self.phone,
            null_ratio=self.null_ratio,
            name=self.name,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_sync_run_milestone(code: str, label: str) -> BatchedSyncRunMilestone:
    """Starts a batched sync run milestone in status new."""
    return BatchedSyncRunMilestone(
        code=code,
        label=label,
        phone="",
        null_ratio=0.0,
        name="",
        locale="",
        status=BatchedSyncRunMilestoneStatus.NEW,
    )


class BatchedSyncRunMilestoneRule(Protocol):
    """A rule a batched sync run milestone must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSyncRunMilestone) -> list[str]: ...


@dataclass
class BatchedSyncRunMilestoneNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSyncRunMilestone) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSyncRunMilestoneRequiredCodeRule:
    message: str

    def check(self, item: BatchedSyncRunMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSyncRunMilestoneRequiredNameRule:
    message: str

    def check(self, item: BatchedSyncRunMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSyncRunMilestoneValidator:
    """Runs every rule of a batched sync run milestone."""

    rules: list[BatchedSyncRunMilestoneRule]

    def validate(self, item: BatchedSyncRunMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedSyncRunMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSyncRunMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_sync_run_milestone_validator() -> BatchedSyncRunMilestoneValidator:
    return BatchedSyncRunMilestoneValidator(
        rules=[BatchedSyncRunMilestoneNullRatioRangeRule(min=4.0, max=2752.0), BatchedSyncRunMilestoneRequiredCodeRule(message="batched sync run milestone needs a value"), BatchedSyncRunMilestoneRequiredNameRule(message="batched sync run milestone needs an entry")],
    )


class BatchedSyncRunMilestoneStore(Protocol):
    """Keeps batched sync run milestones by code."""

    def find(self, code: str) -> BatchedSyncRunMilestone | None: ...

    def save(self, item: BatchedSyncRunMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSyncRunMilestone]: ...


@dataclass
class MemoryBatchedSyncRunMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSyncRunMilestone]
    order: list[str]

    def find(self, code: str) -> BatchedSyncRunMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSyncRunMilestone) -> None:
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

    def list(self) -> list[BatchedSyncRunMilestone]:
        out: list[BatchedSyncRunMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_sync_run_milestone_store() -> BatchedSyncRunMilestoneStore:
    return MemoryBatchedSyncRunMilestoneStore(items={}, order=[])


@dataclass
class CachedBatchedSyncRunMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSyncRunMilestoneStore
    entries: dict[str, BatchedSyncRunMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSyncRunMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSyncRunMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSyncRunMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSyncRunMilestone]:
        return self.inner.list()


def new_cached_batched_sync_run_milestone_store(
    inner: MemoryBatchedSyncRunMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BatchedSyncRunMilestoneStore:
    return CachedBatchedSyncRunMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSyncRunMilestoneQuery:
    """Selects batched sync run milestones. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSyncRunMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSyncRunMilestone]) -> list[BatchedSyncRunMilestone]:
        matched: list[BatchedSyncRunMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_sync_run_milestones(
    store: BatchedSyncRunMilestoneStore,
    query: BatchedSyncRunMilestoneQuery,
) -> list[BatchedSyncRunMilestone]:
    return query.apply(store.list())


@dataclass
class BatchedSyncRunMilestoneView:
    """How screens and exports show a batched sync run milestone."""

    code_text: str
    label: str
    phone: str
    null_ratio: str
    name: str
    locale: str
    status_label: str


def to_batched_sync_run_milestone_view(item: BatchedSyncRunMilestone) -> BatchedSyncRunMilestoneView:
    return BatchedSyncRunMilestoneView(
        code_text=truncate(item.code, 64),
        label=item.label,
        phone=truncate(item.phone, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        name=truncate(item.name, 64),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_batched_sync_run_milestone_views(items: list[BatchedSyncRunMilestone]) -> list[BatchedSyncRunMilestoneView]:
    views: list[BatchedSyncRunMilestoneView] = []
    for item in items:
        views.append(to_batched_sync_run_milestone_view(item))
    return views


def sum_batched_sync_run_milestone_view(view: BatchedSyncRunMilestoneView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    return parsed_null_ratio


@dataclass
class BatchedSyncRunMilestoneReport:
    """Totals of batched sync run milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_batched_sync_run_milestone_report(
    title: str,
    items: list[BatchedSyncRunMilestone],
    clock: Clock,
) -> BatchedSyncRunMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedSyncRunMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedSyncRunMilestoneService:
    """Moves batched sync run milestones through their life cycle and keeps a journal of what it did."""

    store: BatchedSyncRunMilestoneStore
    validator: BatchedSyncRunMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched sync run milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedSyncRunMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched sync run milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedSyncRunMilestoneStatus.FAILED)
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


def new_batched_sync_run_milestone_service(
    store: BatchedSyncRunMilestoneStore,
    clock: Clock,
) -> BatchedSyncRunMilestoneService:
    return BatchedSyncRunMilestoneService(
        store=store,
        validator=default_batched_sync_run_milestone_validator(),
        clock=clock,
        journal=[],
    )


def batched_sync_run_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_sync_run_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
