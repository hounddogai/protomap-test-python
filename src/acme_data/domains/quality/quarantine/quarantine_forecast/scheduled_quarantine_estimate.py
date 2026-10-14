"""Scheduled quarantine estimates: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_notice.scheduled_quarantine_window import (
    ScheduledQuarantineWindow,
    normalize_scheduled_quarantine_window_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQuarantineEstimateStatus(StrEnum):
    """Where a scheduled quarantine estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQuarantineEstimate:
    """One scheduled quarantine estimate, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    schema_version: int
    version: int
    name: str
    duration_minutes: int
    batch_size: int
    amount: float
    visible: bool
    timezone: str
    status: ScheduledQuarantineEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineEstimateStatus) -> bool:
        match self.status:
            case ScheduledQuarantineEstimateStatus.DRAFT:
                return next_ == ScheduledQuarantineEstimateStatus.ACTIVE or next_ == ScheduledQuarantineEstimateStatus.SUSPENDED
            case ScheduledQuarantineEstimateStatus.PENDING:
                return next_ == ScheduledQuarantineEstimateStatus.ACTIVE or next_ == ScheduledQuarantineEstimateStatus.CLOSED
            case ScheduledQuarantineEstimateStatus.ACTIVE:
                match next_:
                    case ScheduledQuarantineEstimateStatus.SUSPENDED:
                        return True
                return False
            case ScheduledQuarantineEstimateStatus.SUSPENDED:
                match next_:
                    case ScheduledQuarantineEstimateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQuarantineEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.version) * self.amount, 2)

    def copy(self) -> ScheduledQuarantineEstimate:
        return ScheduledQuarantineEstimate(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            schema_version=self.schema_version,
            version=self.version,
            name=self.name,
            duration_minutes=self.duration_minutes,
            batch_size=self.batch_size,
            amount=self.amount,
            visible=self.visible,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_quarantine_estimate(code: str, label: str) -> ScheduledQuarantineEstimate:
    """Starts a scheduled quarantine estimate in status draft."""
    return ScheduledQuarantineEstimate(
        code=code,
        label=label,
        watermark=0,
        schema_version=0,
        version=0,
        name="",
        duration_minutes=0,
        batch_size=0,
        amount=0.0,
        visible=False,
        timezone="",
        status=ScheduledQuarantineEstimateStatus.DRAFT,
    )


class ScheduledQuarantineEstimateStore(Protocol):
    """Keeps scheduled quarantine estimates by code."""

    def find(self, code: str) -> ScheduledQuarantineEstimate | None: ...

    def save(self, item: ScheduledQuarantineEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineEstimate]: ...


@dataclass
class MemoryScheduledQuarantineEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineEstimate]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineEstimate) -> None:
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

    def list(self) -> list[ScheduledQuarantineEstimate]:
        out: list[ScheduledQuarantineEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_estimate_store() -> ScheduledQuarantineEstimateStore:
    return MemoryScheduledQuarantineEstimateStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineEstimateStore
    entries: dict[str, ScheduledQuarantineEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineEstimate]:
        return self.inner.list()


def new_cached_scheduled_quarantine_estimate_store(
    inner: MemoryScheduledQuarantineEstimateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineEstimateStore:
    return CachedScheduledQuarantineEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineEstimateQuery:
    """Selects scheduled quarantine estimates. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineEstimate]) -> list[ScheduledQuarantineEstimate]:
        matched: list[ScheduledQuarantineEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_estimates(
    store: ScheduledQuarantineEstimateStore,
    query: ScheduledQuarantineEstimateQuery,
) -> list[ScheduledQuarantineEstimate]:
    return query.apply(store.list())


@dataclass
class ScheduledQuarantineEstimateView:
    """How screens and exports show a scheduled quarantine estimate."""

    code: str
    label: str
    watermark: str
    schema_version_text: str
    version: str
    name_text: str
    duration_minutes: str
    batch_size_text: str
    amount_text: str
    visible_text: str
    timezone: str
    status_label: str


def to_scheduled_quarantine_estimate_view(item: ScheduledQuarantineEstimate) -> ScheduledQuarantineEstimateView:
    return ScheduledQuarantineEstimateView(
        code=item.code,
        label=item.label,
        watermark=str(item.watermark),
        schema_version_text=str(item.schema_version),
        version=str(item.version),
        name_text=item.name,
        duration_minutes=str(item.duration_minutes),
        batch_size_text=str(item.batch_size),
        amount_text=format(item.amount, ".2f"),
        visible_text=f"{item.visible}",
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_quarantine_estimate_views(
    items: list[ScheduledQuarantineEstimate],
) -> list[ScheduledQuarantineEstimateView]:
    views: list[ScheduledQuarantineEstimateView] = []
    for item in items:
        views.append(to_scheduled_quarantine_estimate_view(item))
    return views


def sum_scheduled_quarantine_estimate_view(view: ScheduledQuarantineEstimateView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_schema_version = int(view.schema_version_text)
    parsed_version = int(view.version)
    return float(parsed_watermark) + float(parsed_schema_version) + float(parsed_version)


@dataclass
class ScheduledQuarantineEstimateReport:
    """Totals of scheduled quarantine estimates by label."""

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


def build_scheduled_quarantine_estimate_report(
    title: str,
    items: list[ScheduledQuarantineEstimate],
    clock: Clock,
) -> ScheduledQuarantineEstimateReport:
    groups: dict[str, list[ScheduledQuarantineEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQuarantineEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ScheduledQuarantineEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_quarantine_estimate_code(code: str) -> str:
    """Puts a scheduled quarantine estimate code in its canonical SQE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQE-"):
        return clean
    return f"SQE-{clean.replace(' ', '-')}"


def merge_scheduled_quarantine_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_quarantine_windows_for_estimate(items: list[ScheduledQuarantineWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_quarantine_estimates_from_window(
    items: list[ScheduledQuarantineWindow],
) -> list[ScheduledQuarantineEstimate]:
    out: list[ScheduledQuarantineEstimate] = []
    for item in items:
        derived = new_scheduled_quarantine_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_scheduled_quarantine_estimate(item: ScheduledQuarantineEstimate) -> str:
    return normalize_scheduled_quarantine_window_code(item.code)
