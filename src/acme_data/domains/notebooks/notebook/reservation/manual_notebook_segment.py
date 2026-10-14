"""Manual notebook segments: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualNotebookSegmentStatus(StrEnum):
    """Where a manual notebook segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualNotebookSegment:
    """The record of a manual notebook segment and its current status."""

    code: str
    name: str
    quantity: int
    description: str
    drift: float
    contact_email: str
    minimum: float
    row_count: int
    currency: str
    status: ManualNotebookSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualNotebookSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualNotebookSegmentStatus) -> bool:
        match self.status:
            case ManualNotebookSegmentStatus.DRAFT:
                match next_:
                    case ManualNotebookSegmentStatus.ACTIVE:
                        return True
                return False
            case ManualNotebookSegmentStatus.PENDING:
                return next_ == ManualNotebookSegmentStatus.SUSPENDED or next_ == ManualNotebookSegmentStatus.CLOSED
            case ManualNotebookSegmentStatus.ACTIVE:
                match next_:
                    case ManualNotebookSegmentStatus.SUSPENDED | ManualNotebookSegmentStatus.CLOSED:
                        return True
                return False
            case ManualNotebookSegmentStatus.SUSPENDED:
                return next_ == ManualNotebookSegmentStatus.CLOSED
        return False

    def move_to(self, next_: ManualNotebookSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual notebook segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(float(self.quantity) + float(self.row_count), 2)

    def copy(self) -> ManualNotebookSegment:
        return ManualNotebookSegment(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            description=self.description,
            drift=self.drift,
            contact_email=self.contact_email,
            minimum=self.minimum,
            row_count=self.row_count,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_notebook_segment(code: str, name: str) -> ManualNotebookSegment:
    """Starts a manual notebook segment in status draft."""
    return ManualNotebookSegment(
        code=code,
        name=name,
        quantity=0,
        description="",
        drift=0.0,
        contact_email="",
        minimum=0.0,
        row_count=0,
        currency="",
        status=ManualNotebookSegmentStatus.DRAFT,
    )


class ManualNotebookSegmentStore(Protocol):
    """Keeps manual notebook segments by code."""

    def find(self, code: str) -> ManualNotebookSegment | None: ...

    def save(self, item: ManualNotebookSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualNotebookSegment]: ...


@dataclass
class MemoryManualNotebookSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualNotebookSegment]
    order: list[str]

    def find(self, code: str) -> ManualNotebookSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualNotebookSegment) -> None:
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

    def list(self) -> list[ManualNotebookSegment]:
        out: list[ManualNotebookSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_notebook_segment_store() -> ManualNotebookSegmentStore:
    return MemoryManualNotebookSegmentStore(items={}, order=[])


@dataclass
class CachedManualNotebookSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualNotebookSegmentStore
    entries: dict[str, ManualNotebookSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualNotebookSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualNotebookSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualNotebookSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualNotebookSegment]:
        return self.inner.list()


def new_cached_manual_notebook_segment_store(
    inner: MemoryManualNotebookSegmentStore,
    ttl: int,
    clock: Clock,
) -> ManualNotebookSegmentStore:
    return CachedManualNotebookSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualNotebookSegmentQuery:
    """Selects manual notebook segments. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualNotebookSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualNotebookSegment]) -> list[ManualNotebookSegment]:
        matched: list[ManualNotebookSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_notebook_segments(
    store: ManualNotebookSegmentStore,
    query: ManualNotebookSegmentQuery,
) -> list[ManualNotebookSegment]:
    return query.apply(store.list())


@dataclass
class ManualNotebookSegmentView:
    """How screens and exports show a manual notebook segment."""

    code: str
    name: str
    quantity: str
    description: str
    drift: str
    contact_email: str
    minimum: str
    row_count_text: str
    currency: str
    status_label: str


def to_manual_notebook_segment_view(item: ManualNotebookSegment) -> ManualNotebookSegmentView:
    return ManualNotebookSegmentView(
        code=truncate(item.code, 120),
        name=item.name,
        quantity=str(item.quantity),
        description=item.description,
        drift=format(item.drift, ".2f"),
        contact_email=truncate(item.contact_email, 120),
        minimum=format(item.minimum, ".2f"),
        row_count_text=str(item.row_count),
        currency=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_manual_notebook_segment_views(items: list[ManualNotebookSegment]) -> list[ManualNotebookSegmentView]:
    views: list[ManualNotebookSegmentView] = []
    for item in items:
        views.append(to_manual_notebook_segment_view(item))
    return views


def sum_manual_notebook_segment_view(view: ManualNotebookSegmentView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift)
    parsed_minimum = float(view.minimum)
    return float(parsed_quantity) + parsed_drift + parsed_minimum


def manual_notebook_segment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def manual_notebook_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70287.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70287.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_notebook_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-notebook-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
