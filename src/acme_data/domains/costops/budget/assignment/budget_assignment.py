"""Budget assignments: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetAssignmentStatus(StrEnum):
    """Where a budget assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BudgetAssignment:
    """The record of a budget assignment and its current status."""

    code: str
    name: str
    retries: int
    tags: list[str]
    duration_minutes: int
    external_ref: str
    schema_version: int
    notes: str
    version: int
    status: BudgetAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BudgetAssignmentStatus) -> bool:
        match self.status:
            case BudgetAssignmentStatus.NEW:
                return next_ == BudgetAssignmentStatus.FAILED
            case BudgetAssignmentStatus.QUEUED:
                return next_ == BudgetAssignmentStatus.DONE or next_ == BudgetAssignmentStatus.FAILED
            case BudgetAssignmentStatus.RUNNING:
                return next_ == BudgetAssignmentStatus.FAILED
            case BudgetAssignmentStatus.DONE:
                return next_ == BudgetAssignmentStatus.FAILED
        return False

    def move_to(self, next_: BudgetAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'budget assignment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.duration_minutes) * float(self.retries), 2)

    def copy(self) -> BudgetAssignment:
        return BudgetAssignment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            tags=self.tags,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            notes=self.notes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_assignment(code: str, name: str) -> BudgetAssignment:
    """Starts a budget assignment in status new."""
    return BudgetAssignment(
        code=code,
        name=name,
        retries=0,
        tags=[],
        duration_minutes=0,
        external_ref="",
        schema_version=0,
        notes="",
        version=0,
        status=BudgetAssignmentStatus.NEW,
    )


class BudgetAssignmentStore(Protocol):
    """Keeps budget assignments by code."""

    def find(self, code: str) -> BudgetAssignment | None: ...

    def save(self, item: BudgetAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetAssignment]: ...


@dataclass
class MemoryBudgetAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetAssignment]
    order: list[str]

    def find(self, code: str) -> BudgetAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetAssignment) -> None:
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

    def list(self) -> list[BudgetAssignment]:
        out: list[BudgetAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_assignment_store() -> BudgetAssignmentStore:
    return MemoryBudgetAssignmentStore(items={}, order=[])


@dataclass
class CachedBudgetAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetAssignmentStore
    entries: dict[str, BudgetAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetAssignment]:
        return self.inner.list()


def new_cached_budget_assignment_store(
    inner: MemoryBudgetAssignmentStore,
    ttl: int,
    clock: Clock,
) -> BudgetAssignmentStore:
    return CachedBudgetAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetAssignmentQuery:
    """Selects budget assignments. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetAssignment]) -> list[BudgetAssignment]:
        matched: list[BudgetAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_assignments(store: BudgetAssignmentStore, query: BudgetAssignmentQuery) -> list[BudgetAssignment]:
    return query.apply(store.list())


@dataclass
class BudgetAssignmentView:
    """How screens and exports show a budget assignment."""

    code: str
    name: str
    retries: str
    duration_minutes: str
    external_ref: str
    schema_version: str
    notes_text: str
    version: str
    status_label: str


def to_budget_assignment_view(item: BudgetAssignment) -> BudgetAssignmentView:
    return BudgetAssignmentView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 120),
        retries=str(item.retries),
        duration_minutes=str(item.duration_minutes),
        external_ref=truncate(item.external_ref, 40),
        schema_version=str(item.schema_version),
        notes_text=truncate(item.notes, 40),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_budget_assignment_views(items: list[BudgetAssignment]) -> list[BudgetAssignmentView]:
    views: list[BudgetAssignmentView] = []
    for item in items:
        views.append(to_budget_assignment_view(item))
    return views


def sum_budget_assignment_view(view: BudgetAssignmentView) -> float:
    parsed_retries = int(view.retries)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_retries) + float(parsed_duration_minutes) + float(parsed_schema_version)


@dataclass
class BudgetAssignmentReport:
    """Totals of budget assignments by name."""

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


def build_budget_assignment_report(
    title: str,
    items: list[BudgetAssignment],
    clock: Clock,
) -> BudgetAssignmentReport:
    groups: dict[str, list[BudgetAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BudgetAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return BudgetAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_budget_assignment_code(code: str) -> str:
    """Puts a budget assignment code in its canonical BA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BA-"):
        return clean
    return f"BA-{clean.replace(' ', '-')}"


def classify_budget_assignment(score: float) -> str:
    """Names the band a budget assignment score falls in."""
    if score < 1.6:
        return "watch"
    if score < 11.6:
        return "minimal"
    if score < 45.8:
        return "high"
    if score < 84.7:
        return "ok"
    return "elevated"


def merge_budget_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
