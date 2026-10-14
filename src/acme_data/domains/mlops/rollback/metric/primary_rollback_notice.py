"""Primary rollback notices: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryRollbackNoticeStatus(StrEnum):
    """Where a primary rollback notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryRollbackNotice:
    """A primary rollback notice as the rollback team keeps it."""

    code: str
    label: str
    locale: str
    bytes_scanned: int
    channel: str
    job_id: str
    sample_rate: float
    attributes: dict[str, str]
    cost: float
    ends_at: int
    drift: float
    status: PrimaryRollbackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackNoticeStatus) -> bool:
        match self.status:
            case PrimaryRollbackNoticeStatus.DRAFT:
                match next_:
                    case PrimaryRollbackNoticeStatus.ACTIVE | PrimaryRollbackNoticeStatus.SUSPENDED:
                        return True
                return False
            case PrimaryRollbackNoticeStatus.PENDING:
                return next_ == PrimaryRollbackNoticeStatus.CLOSED
            case PrimaryRollbackNoticeStatus.ACTIVE:
                match next_:
                    case PrimaryRollbackNoticeStatus.SUSPENDED | PrimaryRollbackNoticeStatus.CLOSED:
                        return True
                return False
            case PrimaryRollbackNoticeStatus.SUSPENDED:
                match next_:
                    case PrimaryRollbackNoticeStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRollbackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary rollback notice'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_volume(self) -> float:
        return round(float(self.bytes_scanned) + self.drift, 2)

    def copy(self) -> PrimaryRollbackNotice:
        return PrimaryRollbackNotice(
            code=self.code,
            label=self.label,
            locale=self.locale,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            attributes=self.attributes,
            cost=self.cost,
            ends_at=self.ends_at,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_primary_rollback_notice(code: str, label: str) -> PrimaryRollbackNotice:
    """Starts a primary rollback notice in status draft."""
    return PrimaryRollbackNotice(
        code=code,
        label=label,
        locale="",
        bytes_scanned=0,
        channel="",
        job_id="",
        sample_rate=0.0,
        attributes={},
        cost=0.0,
        ends_at=0,
        drift=0.0,
        status=PrimaryRollbackNoticeStatus.DRAFT,
    )


class PrimaryRollbackNoticeStore(Protocol):
    """Keeps primary rollback notices by code."""

    def find(self, code: str) -> PrimaryRollbackNotice | None: ...

    def save(self, item: PrimaryRollbackNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRollbackNotice]: ...


@dataclass
class MemoryPrimaryRollbackNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRollbackNotice]
    order: list[str]

    def find(self, code: str) -> PrimaryRollbackNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRollbackNotice) -> None:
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

    def list(self) -> list[PrimaryRollbackNotice]:
        out: list[PrimaryRollbackNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rollback_notice_store() -> PrimaryRollbackNoticeStore:
    return MemoryPrimaryRollbackNoticeStore(items={}, order=[])


@dataclass
class CachedPrimaryRollbackNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRollbackNoticeStore
    entries: dict[str, PrimaryRollbackNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRollbackNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRollbackNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRollbackNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRollbackNotice]:
        return self.inner.list()


def new_cached_primary_rollback_notice_store(
    inner: MemoryPrimaryRollbackNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRollbackNoticeStore:
    return CachedPrimaryRollbackNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRollbackNoticeQuery:
    """Selects primary rollback notices. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRollbackNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRollbackNotice]) -> list[PrimaryRollbackNotice]:
        matched: list[PrimaryRollbackNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rollback_notices(
    store: PrimaryRollbackNoticeStore,
    query: PrimaryRollbackNoticeQuery,
) -> list[PrimaryRollbackNotice]:
    return query.apply(store.list())


@dataclass
class PrimaryRollbackNoticeView:
    """How screens and exports show a primary rollback notice."""

    code: str
    label: str
    locale: str
    bytes_scanned_text: str
    channel_text: str
    job_id: str
    sample_rate: str
    cost: str
    ends_at_text: str
    drift_text: str
    status_label: str


def to_primary_rollback_notice_view(item: PrimaryRollbackNotice) -> PrimaryRollbackNoticeView:
    return PrimaryRollbackNoticeView(
        code=truncate(item.code, 64),
        label=item.label,
        locale=item.locale,
        bytes_scanned_text=str(item.bytes_scanned),
        channel_text=item.channel,
        job_id=truncate(item.job_id, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        cost=format(item.cost, ".2f"),
        ends_at_text=str(item.ends_at),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_notice_views(items: list[PrimaryRollbackNotice]) -> list[PrimaryRollbackNoticeView]:
    views: list[PrimaryRollbackNoticeView] = []
    for item in items:
        views.append(to_primary_rollback_notice_view(item))
    return views


def sum_primary_rollback_notice_view(view: PrimaryRollbackNoticeView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost)
    return float(parsed_bytes_scanned) + parsed_sample_rate + parsed_cost


@dataclass
class PrimaryRollbackNoticeReport:
    """Totals of primary rollback notices by locale."""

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


def build_primary_rollback_notice_report(
    title: str,
    items: list[PrimaryRollbackNotice],
    clock: Clock,
) -> PrimaryRollbackNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryRollbackNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_rollback_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46818.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_rollback_notice_code(code: str) -> str:
    """Puts a primary rollback notice code in its canonical PRN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRN-"):
        return clean
    return f"PRN-{clean.replace(' ', '-')}"


def primary_rollback_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_primary_rollback_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
