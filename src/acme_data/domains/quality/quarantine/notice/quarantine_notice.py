"""Quarantine notices: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.summary.regional_rule_set_digest import RegionalRuleSetDigest
from acme_data.domains.quality.rule_set.summary.rule_set_review import classify_rule_set_review
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineNoticeStatus(StrEnum):
    """Where a quarantine notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QuarantineNotice:
    """The record of a quarantine notice and its current status."""

    code: str
    label: str
    summary: str
    column: str
    dataset_id: str
    created_at: int
    budget: float
    contact_email: str
    region: str
    ends_at: int
    cost: float
    status: QuarantineNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineNoticeStatus) -> bool:
        match self.status:
            case QuarantineNoticeStatus.CREATED:
                match next_:
                    case QuarantineNoticeStatus.PUBLISHED | QuarantineNoticeStatus.RETIRED:
                        return True
                return False
            case QuarantineNoticeStatus.VALIDATED:
                return next_ == QuarantineNoticeStatus.PUBLISHED or next_ == QuarantineNoticeStatus.RETIRED
            case QuarantineNoticeStatus.PUBLISHED:
                return next_ == QuarantineNoticeStatus.RETIRED
        return False

    def move_to(self, next_: QuarantineNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'quarantine notice'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.created_at) + self.budget, 2)

    def copy(self) -> QuarantineNotice:
        return QuarantineNotice(
            code=self.code,
            label=self.label,
            summary=self.summary,
            column=self.column,
            dataset_id=self.dataset_id,
            created_at=self.created_at,
            budget=self.budget,
            contact_email=self.contact_email,
            region=self.region,
            ends_at=self.ends_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_quarantine_notice(code: str, label: str) -> QuarantineNotice:
    """Starts a quarantine notice in status created."""
    return QuarantineNotice(
        code=code,
        label=label,
        summary="",
        column="",
        dataset_id="",
        created_at=0,
        budget=0.0,
        contact_email="",
        region="",
        ends_at=0,
        cost=0.0,
        status=QuarantineNoticeStatus.CREATED,
    )


class QuarantineNoticeStore(Protocol):
    """Keeps quarantine notices by code."""

    def find(self, code: str) -> QuarantineNotice | None: ...

    def save(self, item: QuarantineNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineNotice]: ...


@dataclass
class MemoryQuarantineNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineNotice]
    order: list[str]

    def find(self, code: str) -> QuarantineNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineNotice) -> None:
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

    def list(self) -> list[QuarantineNotice]:
        out: list[QuarantineNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_notice_store() -> QuarantineNoticeStore:
    return MemoryQuarantineNoticeStore(items={}, order=[])


@dataclass
class CachedQuarantineNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineNoticeStore
    entries: dict[str, QuarantineNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineNotice]:
        return self.inner.list()


def new_cached_quarantine_notice_store(
    inner: MemoryQuarantineNoticeStore,
    ttl: int,
    clock: Clock,
) -> QuarantineNoticeStore:
    return CachedQuarantineNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineNoticeQuery:
    """Selects quarantine notices. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineNotice) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineNotice]) -> list[QuarantineNotice]:
        matched: list[QuarantineNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_notices(store: QuarantineNoticeStore, query: QuarantineNoticeQuery) -> list[QuarantineNotice]:
    return query.apply(store.list())


@dataclass
class QuarantineNoticeView:
    """How screens and exports show a quarantine notice."""

    code: str
    label_text: str
    summary_text: str
    column_text: str
    dataset_id: str
    created_at: str
    budget: str
    contact_email: str
    region: str
    ends_at: str
    cost: str
    status_label: str


def to_quarantine_notice_view(item: QuarantineNotice) -> QuarantineNoticeView:
    return QuarantineNoticeView(
        code=item.code,
        label_text=truncate(item.label, 64),
        summary_text=item.summary,
        column_text=item.column,
        dataset_id=item.dataset_id,
        created_at=str(item.created_at),
        budget=format(item.budget, ".2f"),
        contact_email=item.contact_email,
        region=truncate(item.region, 80),
        ends_at=str(item.ends_at),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_notice_views(items: list[QuarantineNotice]) -> list[QuarantineNoticeView]:
    views: list[QuarantineNoticeView] = []
    for item in items:
        views.append(to_quarantine_notice_view(item))
    return views


def sum_quarantine_notice_view(view: QuarantineNoticeView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_budget = float(view.budget)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_created_at) + parsed_budget + float(parsed_ends_at)


@dataclass
class QuarantineNoticeReport:
    """Totals of quarantine notices by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_quarantine_notice_report(
    title: str,
    items: list[QuarantineNotice],
    clock: Clock,
) -> QuarantineNoticeReport:
    groups: dict[str, list[QuarantineNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return QuarantineNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_quarantine_notice(score: float) -> str:
    """Names the band a quarantine notice score falls in."""
    if score < 30.0:
        return "low"
    if score < 72.0:
        return "ok"
    if score < 74.7:
        return "critical"
    return "medium"


def normalize_quarantine_notice_code(code: str) -> str:
    """Puts a quarantine notice code in its canonical QN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QN-"):
        return clean
    return f"QN-{clean.replace(' ', '-')}"


def quarantine_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_regional_rule_set_digests_for_notice(items: list[RegionalRuleSetDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_quarantine_notices_from_digest(items: list[RegionalRuleSetDigest]) -> list[QuarantineNotice]:
    out: list[QuarantineNotice] = []
    for item in items:
        derived = new_quarantine_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_quarantine_notice(item: QuarantineNotice) -> str:
    return classify_rule_set_review(item.net_exposure())
