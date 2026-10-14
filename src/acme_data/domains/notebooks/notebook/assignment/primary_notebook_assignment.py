"""Primary notebook assignments: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryNotebookAssignmentStatus(StrEnum):
    """Where a primary notebook assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryNotebookAssignment:
    """The record of a primary notebook assignment and its current status."""

    code: str
    label: str
    segment: str
    threshold: float
    channel: str
    amount: float
    discount: float
    status: PrimaryNotebookAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryNotebookAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryNotebookAssignmentStatus) -> bool:
        match self.status:
            case PrimaryNotebookAssignmentStatus.NEW:
                match next_:
                    case PrimaryNotebookAssignmentStatus.DONE:
                        return True
                return False
            case PrimaryNotebookAssignmentStatus.QUEUED:
                return next_ == PrimaryNotebookAssignmentStatus.RUNNING or next_ == PrimaryNotebookAssignmentStatus.DONE
            case PrimaryNotebookAssignmentStatus.RUNNING:
                match next_:
                    case PrimaryNotebookAssignmentStatus.DONE:
                        return True
                return False
            case PrimaryNotebookAssignmentStatus.DONE:
                match next_:
                    case PrimaryNotebookAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryNotebookAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary notebook assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(self.amount * self.discount, 2)

    def copy(self) -> PrimaryNotebookAssignment:
        return PrimaryNotebookAssignment(
            code=self.code,
            label=self.label,
            segment=self.segment,
            threshold=self.threshold,
            channel=self.channel,
            amount=self.amount,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_notebook_assignment(code: str, label: str) -> PrimaryNotebookAssignment:
    """Starts a primary notebook assignment in status new."""
    return PrimaryNotebookAssignment(
        code=code,
        label=label,
        segment="",
        threshold=0.0,
        channel="",
        amount=0.0,
        discount=0.0,
        status=PrimaryNotebookAssignmentStatus.NEW,
    )


class PrimaryNotebookAssignmentStore(Protocol):
    """Keeps primary notebook assignments by code."""

    def find(self, code: str) -> PrimaryNotebookAssignment | None: ...

    def save(self, item: PrimaryNotebookAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryNotebookAssignment]: ...


@dataclass
class MemoryPrimaryNotebookAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryNotebookAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryNotebookAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryNotebookAssignment) -> None:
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

    def list(self) -> list[PrimaryNotebookAssignment]:
        out: list[PrimaryNotebookAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_notebook_assignment_store() -> PrimaryNotebookAssignmentStore:
    return MemoryPrimaryNotebookAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryNotebookAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryNotebookAssignmentStore
    entries: dict[str, PrimaryNotebookAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryNotebookAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryNotebookAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryNotebookAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryNotebookAssignment]:
        return self.inner.list()


def new_cached_primary_notebook_assignment_store(
    inner: MemoryPrimaryNotebookAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryNotebookAssignmentStore:
    return CachedPrimaryNotebookAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryNotebookAssignmentQuery:
    """Selects primary notebook assignments. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryNotebookAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryNotebookAssignment]) -> list[PrimaryNotebookAssignment]:
        matched: list[PrimaryNotebookAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_notebook_assignments(
    store: PrimaryNotebookAssignmentStore,
    query: PrimaryNotebookAssignmentQuery,
) -> list[PrimaryNotebookAssignment]:
    return query.apply(store.list())


@dataclass
class PrimaryNotebookAssignmentView:
    """How screens and exports show a primary notebook assignment."""

    code: str
    label: str
    segment: str
    threshold: str
    channel: str
    amount: str
    discount: str
    status_label: str


def to_primary_notebook_assignment_view(item: PrimaryNotebookAssignment) -> PrimaryNotebookAssignmentView:
    return PrimaryNotebookAssignmentView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 64),
        segment=item.segment,
        threshold=format(item.threshold, ".2f"),
        channel=truncate(item.channel, 64),
        amount=format(item.amount, ".2f"),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_notebook_assignment_views(
    items: list[PrimaryNotebookAssignment],
) -> list[PrimaryNotebookAssignmentView]:
    views: list[PrimaryNotebookAssignmentView] = []
    for item in items:
        views.append(to_primary_notebook_assignment_view(item))
    return views


def sum_primary_notebook_assignment_view(view: PrimaryNotebookAssignmentView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_amount = float(view.amount)
    parsed_discount = float(view.discount)
    return parsed_threshold + parsed_amount + parsed_discount


@dataclass
class PrimaryNotebookAssignmentReport:
    """Totals of primary notebook assignments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_notebook_assignment_report(
    title: str,
    items: list[PrimaryNotebookAssignment],
    clock: Clock,
) -> PrimaryNotebookAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryNotebookAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_notebook_assignment_code(code: str) -> str:
    """Puts a primary notebook assignment code in its canonical PNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PNA-"):
        return clean
    return f"PNA-{clean.replace(' ', '-')}"


def classify_primary_notebook_assignment(score: float) -> str:
    """Names the band a primary notebook assignment score falls in."""
    if score < 54.9:
        return "low"
    if score < 95.0:
        return "elevated"
    return "minimal"


def primary_notebook_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_notebook_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
