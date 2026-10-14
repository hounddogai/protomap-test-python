"""Default notebook variances: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultNotebookVarianceStatus(StrEnum):
    """Where a default notebook variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultNotebookVariance:
    """A default notebook variance. Its code is unique within a tenant."""

    code: str
    label: str
    ends_at: int
    phone: str
    segment: str
    status: DefaultNotebookVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookVarianceStatus) -> bool:
        match self.status:
            case DefaultNotebookVarianceStatus.OPEN:
                return next_ == DefaultNotebookVarianceStatus.IN_REVIEW or next_ == DefaultNotebookVarianceStatus.RESOLVED
            case DefaultNotebookVarianceStatus.IN_REVIEW:
                match next_:
                    case DefaultNotebookVarianceStatus.REOPENED | DefaultNotebookVarianceStatus.ARCHIVED:
                        return True
                return False
            case DefaultNotebookVarianceStatus.RESOLVED:
                return next_ == DefaultNotebookVarianceStatus.REOPENED
            case DefaultNotebookVarianceStatus.REOPENED:
                return next_ == DefaultNotebookVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultNotebookVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> DefaultNotebookVariance:
        return DefaultNotebookVariance(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            phone=self.phone,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_notebook_variance(code: str, label: str) -> DefaultNotebookVariance:
    """Starts a default notebook variance in status open."""
    return DefaultNotebookVariance(
        code=code,
        label=label,
        ends_at=0,
        phone="",
        segment="",
        status=DefaultNotebookVarianceStatus.OPEN,
    )


class DefaultNotebookVarianceStore(Protocol):
    """Keeps default notebook variances by code."""

    def find(self, code: str) -> DefaultNotebookVariance | None: ...

    def save(self, item: DefaultNotebookVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookVariance]: ...


@dataclass
class MemoryDefaultNotebookVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookVariance]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookVariance) -> None:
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

    def list(self) -> list[DefaultNotebookVariance]:
        out: list[DefaultNotebookVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_variance_store() -> DefaultNotebookVarianceStore:
    return MemoryDefaultNotebookVarianceStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookVarianceStore
    entries: dict[str, DefaultNotebookVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookVariance]:
        return self.inner.list()


def new_cached_default_notebook_variance_store(
    inner: MemoryDefaultNotebookVarianceStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookVarianceStore:
    return CachedDefaultNotebookVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookVarianceQuery:
    """Selects default notebook variances. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookVariance]) -> list[DefaultNotebookVariance]:
        matched: list[DefaultNotebookVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_variances(
    store: DefaultNotebookVarianceStore,
    query: DefaultNotebookVarianceQuery,
) -> list[DefaultNotebookVariance]:
    return query.apply(store.list())


@dataclass
class DefaultNotebookVarianceView:
    """How screens and exports show a default notebook variance."""

    code: str
    label: str
    ends_at_text: str
    phone: str
    segment_text: str
    status_label: str


def to_default_notebook_variance_view(item: DefaultNotebookVariance) -> DefaultNotebookVarianceView:
    return DefaultNotebookVarianceView(
        code=item.code,
        label=truncate(item.label, 120),
        ends_at_text=str(item.ends_at),
        phone=truncate(item.phone, 80),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_default_notebook_variance_views(items: list[DefaultNotebookVariance]) -> list[DefaultNotebookVarianceView]:
    views: list[DefaultNotebookVarianceView] = []
    for item in items:
        views.append(to_default_notebook_variance_view(item))
    return views


def sum_default_notebook_variance_view(view: DefaultNotebookVarianceView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_ends_at)


@dataclass
class DefaultNotebookVarianceReport:
    """Totals of default notebook variances by segment."""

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


def build_default_notebook_variance_report(
    title: str,
    items: list[DefaultNotebookVariance],
    clock: Clock,
) -> DefaultNotebookVarianceReport:
    groups: dict[str, list[DefaultNotebookVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultNotebookVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DefaultNotebookVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_notebook_variance_code(code: str) -> str:
    """Puts a default notebook variance code in its canonical DNV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DNV-"):
        return clean
    return f"DNV-{clean.replace(' ', '-')}"


def default_notebook_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
