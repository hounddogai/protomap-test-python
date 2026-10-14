"""Analysis drafts: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisDraftStatus(StrEnum):
    """Where a analysis draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisDraft:
    """A analysis draft as the analysis team keeps it."""

    code: str
    label: str
    attempts: int
    source: str
    currency: str
    status: AnalysisDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisDraftStatus) -> bool:
        match self.status:
            case AnalysisDraftStatus.CREATED:
                return next_ == AnalysisDraftStatus.RETIRED
            case AnalysisDraftStatus.VALIDATED:
                return next_ == AnalysisDraftStatus.RETIRED
            case AnalysisDraftStatus.PUBLISHED:
                return next_ == AnalysisDraftStatus.RETIRED
        return False

    def move_to(self, next_: AnalysisDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> AnalysisDraft:
        return AnalysisDraft(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            source=self.source,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_analysis_draft(code: str, label: str) -> AnalysisDraft:
    """Starts a analysis draft in status created."""
    return AnalysisDraft(
        code=code,
        label=label,
        attempts=0,
        source="",
        currency="",
        status=AnalysisDraftStatus.CREATED,
    )


class AnalysisDraftStore(Protocol):
    """Keeps analysis drafts by code."""

    def find(self, code: str) -> AnalysisDraft | None: ...

    def save(self, item: AnalysisDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisDraft]: ...


@dataclass
class MemoryAnalysisDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisDraft]
    order: list[str]

    def find(self, code: str) -> AnalysisDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisDraft) -> None:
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

    def list(self) -> list[AnalysisDraft]:
        out: list[AnalysisDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_draft_store() -> AnalysisDraftStore:
    return MemoryAnalysisDraftStore(items={}, order=[])


@dataclass
class CachedAnalysisDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisDraftStore
    entries: dict[str, AnalysisDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisDraft]:
        return self.inner.list()


def new_cached_analysis_draft_store(inner: MemoryAnalysisDraftStore, ttl: int, clock: Clock) -> AnalysisDraftStore:
    return CachedAnalysisDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisDraftQuery:
    """Selects analysis drafts. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisDraft]) -> list[AnalysisDraft]:
        matched: list[AnalysisDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_drafts(store: AnalysisDraftStore, query: AnalysisDraftQuery) -> list[AnalysisDraft]:
    return query.apply(store.list())


@dataclass
class AnalysisDraftView:
    """How screens and exports show a analysis draft."""

    code: str
    label: str
    attempts: str
    source: str
    currency: str
    status_label: str


def to_analysis_draft_view(item: AnalysisDraft) -> AnalysisDraftView:
    return AnalysisDraftView(
        code=item.code,
        label=item.label,
        attempts=str(item.attempts),
        source=item.source,
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_draft_views(items: list[AnalysisDraft]) -> list[AnalysisDraftView]:
    views: list[AnalysisDraftView] = []
    for item in items:
        views.append(to_analysis_draft_view(item))
    return views


def sum_analysis_draft_view(view: AnalysisDraftView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class AnalysisDraftReport:
    """Totals of analysis drafts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_analysis_draft_report(title: str, items: list[AnalysisDraft], clock: Clock) -> AnalysisDraftReport:
    groups: dict[str, list[AnalysisDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AnalysisDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_analysis_draft(score: float) -> str:
    """Names the band a analysis draft score falls in."""
    if score < 35.9:
        return "low"
    if score < 77.7:
        return "minimal"
    if score < 84.4:
        return "ok"
    return "critical"
