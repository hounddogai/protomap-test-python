"""Lenient retention drafts: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRetentionDraftStatus(StrEnum):
    """Where a lenient retention draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LenientRetentionDraft:
    """A lenient retention draft. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    approved: bool
    budget: float
    feature_name: str
    ceiling: float
    score: float
    reviewer: str
    status: LenientRetentionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionDraftStatus) -> bool:
        match self.status:
            case LenientRetentionDraftStatus.CREATED:
                match next_:
                    case LenientRetentionDraftStatus.RETIRED:
                        return True
                return False
            case LenientRetentionDraftStatus.VALIDATED:
                match next_:
                    case LenientRetentionDraftStatus.PUBLISHED:
                        return True
                return False
            case LenientRetentionDraftStatus.PUBLISHED:
                return next_ == LenientRetentionDraftStatus.RETIRED
        return False

    def move_to(self, next_: LenientRetentionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient retention draft'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.budget * self.score, 2)

    def copy(self) -> LenientRetentionDraft:
        return LenientRetentionDraft(
            code=self.code,
            label=self.label,
            visible=self.visible,
            approved=self.approved,
            budget=self.budget,
            feature_name=self.feature_name,
            ceiling=self.ceiling,
            score=self.score,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_retention_draft(code: str, label: str) -> LenientRetentionDraft:
    """Starts a lenient retention draft in status created."""
    return LenientRetentionDraft(
        code=code,
        label=label,
        visible=False,
        approved=False,
        budget=0.0,
        feature_name="",
        ceiling=0.0,
        score=0.0,
        reviewer="",
        status=LenientRetentionDraftStatus.CREATED,
    )


class LenientRetentionDraftStore(Protocol):
    """Keeps lenient retention drafts by code."""

    def find(self, code: str) -> LenientRetentionDraft | None: ...

    def save(self, item: LenientRetentionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionDraft]: ...


@dataclass
class MemoryLenientRetentionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionDraft]
    order: list[str]

    def find(self, code: str) -> LenientRetentionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionDraft) -> None:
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

    def list(self) -> list[LenientRetentionDraft]:
        out: list[LenientRetentionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_draft_store() -> LenientRetentionDraftStore:
    return MemoryLenientRetentionDraftStore(items={}, order=[])


@dataclass
class CachedLenientRetentionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionDraftStore
    entries: dict[str, LenientRetentionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionDraft]:
        return self.inner.list()


def new_cached_lenient_retention_draft_store(
    inner: MemoryLenientRetentionDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionDraftStore:
    return CachedLenientRetentionDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionDraftQuery:
    """Selects lenient retention drafts. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionDraft]) -> list[LenientRetentionDraft]:
        matched: list[LenientRetentionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_drafts(
    store: LenientRetentionDraftStore,
    query: LenientRetentionDraftQuery,
) -> list[LenientRetentionDraft]:
    return query.apply(store.list())


@dataclass
class LenientRetentionDraftReport:
    """Totals of lenient retention drafts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_retention_draft_report(
    title: str,
    items: list[LenientRetentionDraft],
    clock: Clock,
) -> LenientRetentionDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientRetentionDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_retention_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_lenient_retention_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_lenient_retention_draft(score: float) -> str:
    """Names the band a lenient retention draft score falls in."""
    if score < 1.7:
        return "critical"
    if score < 25.8:
        return "high"
    if score < 79.0:
        return "medium"
    return "low"
