"""Pending backfill summaries: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingBackfillSummaryStatus(StrEnum):
    """Where a pending backfill summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingBackfillSummary:
    """One pending backfill summary, with what the planners need to act on it."""

    code: str
    label: str
    capacity: int
    owner_id: str
    currency: str
    attributes: dict[str, str]
    channel: str
    contact_email: str
    status: PendingBackfillSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingBackfillSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingBackfillSummaryStatus) -> bool:
        match self.status:
            case PendingBackfillSummaryStatus.CREATED:
                match next_:
                    case PendingBackfillSummaryStatus.PUBLISHED | PendingBackfillSummaryStatus.RETIRED:
                        return True
                return False
            case PendingBackfillSummaryStatus.VALIDATED:
                return next_ == PendingBackfillSummaryStatus.RETIRED
            case PendingBackfillSummaryStatus.PUBLISHED:
                match next_:
                    case PendingBackfillSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingBackfillSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending backfill summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> PendingBackfillSummary:
        return PendingBackfillSummary(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            owner_id=self.owner_id,
            currency=self.currency,
            attributes=self.attributes,
            channel=self.channel,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_backfill_summary(code: str, label: str) -> PendingBackfillSummary:
    """Starts a pending backfill summary in status created."""
    return PendingBackfillSummary(
        code=code,
        label=label,
        capacity=0,
        owner_id="",
        currency="",
        attributes={},
        channel="",
        contact_email="",
        status=PendingBackfillSummaryStatus.CREATED,
    )


class PendingBackfillSummaryStore(Protocol):
    """Keeps pending backfill summaries by code."""

    def find(self, code: str) -> PendingBackfillSummary | None: ...

    def save(self, item: PendingBackfillSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingBackfillSummary]: ...


@dataclass
class MemoryPendingBackfillSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingBackfillSummary]
    order: list[str]

    def find(self, code: str) -> PendingBackfillSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingBackfillSummary) -> None:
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

    def list(self) -> list[PendingBackfillSummary]:
        out: list[PendingBackfillSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_backfill_summary_store() -> PendingBackfillSummaryStore:
    return MemoryPendingBackfillSummaryStore(items={}, order=[])


@dataclass
class CachedPendingBackfillSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingBackfillSummaryStore
    entries: dict[str, PendingBackfillSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingBackfillSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingBackfillSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingBackfillSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingBackfillSummary]:
        return self.inner.list()


def new_cached_pending_backfill_summary_store(
    inner: MemoryPendingBackfillSummaryStore,
    ttl: int,
    clock: Clock,
) -> PendingBackfillSummaryStore:
    return CachedPendingBackfillSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingBackfillSummaryQuery:
    """Selects pending backfill summaries. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingBackfillSummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingBackfillSummary]) -> list[PendingBackfillSummary]:
        matched: list[PendingBackfillSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_backfill_summaries(
    store: PendingBackfillSummaryStore,
    query: PendingBackfillSummaryQuery,
) -> list[PendingBackfillSummary]:
    return query.apply(store.list())


@dataclass
class PendingBackfillSummaryView:
    """How screens and exports show a pending backfill summary."""

    code_text: str
    label: str
    capacity: str
    owner_id: str
    currency_text: str
    channel: str
    contact_email: str
    status_label: str


def to_pending_backfill_summary_view(item: PendingBackfillSummary) -> PendingBackfillSummaryView:
    return PendingBackfillSummaryView(
        code_text=truncate(item.code, 40),
        label=item.label,
        capacity=str(item.capacity),
        owner_id=item.owner_id,
        currency_text=truncate(item.currency, 80),
        channel=truncate(item.channel, 40),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_pending_backfill_summary_views(items: list[PendingBackfillSummary]) -> list[PendingBackfillSummaryView]:
    views: list[PendingBackfillSummaryView] = []
    for item in items:
        views.append(to_pending_backfill_summary_view(item))
    return views


def sum_pending_backfill_summary_view(view: PendingBackfillSummaryView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class PendingBackfillSummaryReport:
    """Totals of pending backfill summaries by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_backfill_summary_report(
    title: str,
    items: list[PendingBackfillSummary],
    clock: Clock,
) -> PendingBackfillSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingBackfillSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_backfill_summary(score: float) -> str:
    """Names the band a pending backfill summary score falls in."""
    if score < 35.4:
        return "ok"
    if score < 39.5:
        return "minimal"
    if score < 55.1:
        return "elevated"
    if score < 75.6:
        return "critical"
    return "high"


def probe_pending_backfill_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-backfill-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_backfill_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
