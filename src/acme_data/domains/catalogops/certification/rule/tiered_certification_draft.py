"""Tiered certification drafts: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.override_item.certification_override import (
    CertificationOverride,
    certification_override_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCertificationDraftStatus(StrEnum):
    """Where a tiered certification draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredCertificationDraft:
    """The record of a tiered certification draft and its current status."""

    code: str
    name: str
    locale: str
    unit: str
    ratio: float
    title: str
    external_ref: str
    partition: str
    tags: list[str]
    rate: float
    status: TieredCertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCertificationDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredCertificationDraftStatus) -> bool:
        match self.status:
            case TieredCertificationDraftStatus.PLANNED:
                match next_:
                    case TieredCertificationDraftStatus.SCHEDULED | TieredCertificationDraftStatus.COMPLETED:
                        return True
                return False
            case TieredCertificationDraftStatus.SCHEDULED:
                match next_:
                    case TieredCertificationDraftStatus.COMPLETED | TieredCertificationDraftStatus.CANCELLED:
                        return True
                return False
            case TieredCertificationDraftStatus.IN_PROGRESS:
                return next_ == TieredCertificationDraftStatus.COMPLETED or next_ == TieredCertificationDraftStatus.CANCELLED
            case TieredCertificationDraftStatus.COMPLETED:
                return next_ == TieredCertificationDraftStatus.CANCELLED
        return False

    def move_to(self, next_: TieredCertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.ratio + self.rate, 2)

    def copy(self) -> TieredCertificationDraft:
        return TieredCertificationDraft(
            code=self.code,
            name=self.name,
            locale=self.locale,
            unit=self.unit,
            ratio=self.ratio,
            title=self.title,
            external_ref=self.external_ref,
            partition=self.partition,
            tags=self.tags,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_certification_draft(code: str, name: str) -> TieredCertificationDraft:
    """Starts a tiered certification draft in status planned."""
    return TieredCertificationDraft(
        code=code,
        name=name,
        locale="",
        unit="",
        ratio=0.0,
        title="",
        external_ref="",
        partition="",
        tags=[],
        rate=0.0,
        status=TieredCertificationDraftStatus.PLANNED,
    )


class TieredCertificationDraftStore(Protocol):
    """Keeps tiered certification drafts by code."""

    def find(self, code: str) -> TieredCertificationDraft | None: ...

    def save(self, item: TieredCertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCertificationDraft]: ...


@dataclass
class MemoryTieredCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCertificationDraft]
    order: list[str]

    def find(self, code: str) -> TieredCertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCertificationDraft) -> None:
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

    def list(self) -> list[TieredCertificationDraft]:
        out: list[TieredCertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_certification_draft_store() -> TieredCertificationDraftStore:
    return MemoryTieredCertificationDraftStore(items={}, order=[])


@dataclass
class CachedTieredCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCertificationDraftStore
    entries: dict[str, TieredCertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCertificationDraft]:
        return self.inner.list()


def new_cached_tiered_certification_draft_store(
    inner: MemoryTieredCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> TieredCertificationDraftStore:
    return CachedTieredCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCertificationDraftQuery:
    """Selects tiered certification drafts. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCertificationDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCertificationDraft]) -> list[TieredCertificationDraft]:
        matched: list[TieredCertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_certification_drafts(
    store: TieredCertificationDraftStore,
    query: TieredCertificationDraftQuery,
) -> list[TieredCertificationDraft]:
    return query.apply(store.list())


@dataclass
class TieredCertificationDraftView:
    """How screens and exports show a tiered certification draft."""

    code_text: str
    name: str
    locale_text: str
    unit: str
    ratio: str
    title_text: str
    external_ref: str
    partition: str
    rate: str
    status_label: str


def to_tiered_certification_draft_view(item: TieredCertificationDraft) -> TieredCertificationDraftView:
    return TieredCertificationDraftView(
        code_text=item.code,
        name=item.name,
        locale_text=item.locale,
        unit=item.unit,
        ratio=format(item.ratio, ".2f"),
        title_text=item.title,
        external_ref=item.external_ref,
        partition=item.partition,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_certification_draft_views(
    items: list[TieredCertificationDraft],
) -> list[TieredCertificationDraftView]:
    views: list[TieredCertificationDraftView] = []
    for item in items:
        views.append(to_tiered_certification_draft_view(item))
    return views


def sum_tiered_certification_draft_view(view: TieredCertificationDraftView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_rate = float(view.rate)
    return parsed_ratio + parsed_rate


@dataclass
class TieredCertificationDraftReport:
    """Totals of tiered certification drafts by locale."""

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


def build_tiered_certification_draft_report(
    title: str,
    items: list[TieredCertificationDraft],
    clock: Clock,
) -> TieredCertificationDraftReport:
    groups: dict[str, list[TieredCertificationDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredCertificationDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return TieredCertificationDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_certification_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_certification_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52208.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52208.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_certification_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tiered_certification_draft_code(code: str) -> str:
    """Puts a tiered certification draft code in its canonical TCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCD-"):
        return clean
    return f"TCD-{clean.replace(' ', '-')}"


def summarize_certification_overrides_for_draft(items: list[CertificationOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_tiered_certification_drafts_from_override(
    items: list[CertificationOverride],
) -> list[TieredCertificationDraft]:
    out: list[TieredCertificationDraft] = []
    for item in items:
        derived = new_tiered_certification_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_tiered_certification_draft(item: TieredCertificationDraft) -> float:
    return certification_override_weight(3, True)
