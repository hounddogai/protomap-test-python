"""Batched classification preferences: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedClassificationPreferenceStatus(StrEnum):
    """Where a batched classification preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedClassificationPreference:
    """A batched classification preference. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    maximum: float
    ratio: float
    window_days: int
    status: BatchedClassificationPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedClassificationPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedClassificationPreferenceStatus) -> bool:
        match self.status:
            case BatchedClassificationPreferenceStatus.DRAFT:
                match next_:
                    case BatchedClassificationPreferenceStatus.ACTIVE:
                        return True
                return False
            case BatchedClassificationPreferenceStatus.PENDING:
                match next_:
                    case BatchedClassificationPreferenceStatus.ACTIVE | BatchedClassificationPreferenceStatus.SUSPENDED:
                        return True
                return False
            case BatchedClassificationPreferenceStatus.ACTIVE:
                match next_:
                    case BatchedClassificationPreferenceStatus.SUSPENDED:
                        return True
                return False
            case BatchedClassificationPreferenceStatus.SUSPENDED:
                return next_ == BatchedClassificationPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: BatchedClassificationPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched classification preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(self.maximum - self.ratio, 2)

    def copy(self) -> BatchedClassificationPreference:
        return BatchedClassificationPreference(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            maximum=self.maximum,
            ratio=self.ratio,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_classification_preference(code: str, title: str) -> BatchedClassificationPreference:
    """Starts a batched classification preference in status draft."""
    return BatchedClassificationPreference(
        code=code,
        title=title,
        timezone="",
        maximum=0.0,
        ratio=0.0,
        window_days=0,
        status=BatchedClassificationPreferenceStatus.DRAFT,
    )


class BatchedClassificationPreferenceStore(Protocol):
    """Keeps batched classification preferences by code."""

    def find(self, code: str) -> BatchedClassificationPreference | None: ...

    def save(self, item: BatchedClassificationPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedClassificationPreference]: ...


@dataclass
class MemoryBatchedClassificationPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedClassificationPreference]
    order: list[str]

    def find(self, code: str) -> BatchedClassificationPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedClassificationPreference) -> None:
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

    def list(self) -> list[BatchedClassificationPreference]:
        out: list[BatchedClassificationPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_classification_preference_store() -> BatchedClassificationPreferenceStore:
    return MemoryBatchedClassificationPreferenceStore(items={}, order=[])


@dataclass
class CachedBatchedClassificationPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedClassificationPreferenceStore
    entries: dict[str, BatchedClassificationPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedClassificationPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedClassificationPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedClassificationPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedClassificationPreference]:
        return self.inner.list()


def new_cached_batched_classification_preference_store(
    inner: MemoryBatchedClassificationPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BatchedClassificationPreferenceStore:
    return CachedBatchedClassificationPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedClassificationPreferenceQuery:
    """Selects batched classification preferences. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedClassificationPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedClassificationPreference]) -> list[BatchedClassificationPreference]:
        matched: list[BatchedClassificationPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_classification_preferences(
    store: BatchedClassificationPreferenceStore,
    query: BatchedClassificationPreferenceQuery,
) -> list[BatchedClassificationPreference]:
    return query.apply(store.list())


@dataclass
class BatchedClassificationPreferenceView:
    """How screens and exports show a batched classification preference."""

    code_text: str
    title: str
    timezone_text: str
    maximum_text: str
    ratio: str
    window_days: str
    status_label: str


def to_batched_classification_preference_view(
    item: BatchedClassificationPreference,
) -> BatchedClassificationPreferenceView:
    return BatchedClassificationPreferenceView(
        code_text=item.code,
        title=truncate(item.title, 80),
        timezone_text=item.timezone,
        maximum_text=format(item.maximum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_batched_classification_preference_views(
    items: list[BatchedClassificationPreference],
) -> list[BatchedClassificationPreferenceView]:
    views: list[BatchedClassificationPreferenceView] = []
    for item in items:
        views.append(to_batched_classification_preference_view(item))
    return views


def sum_batched_classification_preference_view(view: BatchedClassificationPreferenceView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days)
    return parsed_maximum + parsed_ratio + float(parsed_window_days)


@dataclass
class BatchedClassificationPreferenceReport:
    """Totals of batched classification preferences by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_classification_preference_report(
    title: str,
    items: list[BatchedClassificationPreference],
    clock: Clock,
) -> BatchedClassificationPreferenceReport:
    groups: dict[str, list[BatchedClassificationPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedClassificationPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return BatchedClassificationPreferenceReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def batched_classification_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88298.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88298.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_classification_preference_code(code: str) -> str:
    """Puts a batched classification preference code in its canonical BCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCP-"):
        return clean
    return f"BCP-{clean.replace(' ', '-')}"


def batched_classification_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
