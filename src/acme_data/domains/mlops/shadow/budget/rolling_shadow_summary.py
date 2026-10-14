"""Rolling shadow summaries: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingShadowSummaryStatus(StrEnum):
    """Where a rolling shadow summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingShadowSummary:
    """The record of a rolling shadow summary and its current status."""

    code: str
    name: str
    batch_size: int
    description: str
    amount: float
    priority: int
    watermark: int
    status: RollingShadowSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingShadowSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingShadowSummaryStatus) -> bool:
        match self.status:
            case RollingShadowSummaryStatus.DRAFT:
                return next_ == RollingShadowSummaryStatus.ACTIVE or next_ == RollingShadowSummaryStatus.CLOSED
            case RollingShadowSummaryStatus.PENDING:
                return next_ == RollingShadowSummaryStatus.ACTIVE or next_ == RollingShadowSummaryStatus.CLOSED
            case RollingShadowSummaryStatus.ACTIVE:
                match next_:
                    case RollingShadowSummaryStatus.SUSPENDED:
                        return True
                return False
            case RollingShadowSummaryStatus.SUSPENDED:
                return next_ == RollingShadowSummaryStatus.CLOSED
        return False

    def move_to(self, next_: RollingShadowSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling shadow summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.amount - float(self.watermark), 2)

    def copy(self) -> RollingShadowSummary:
        return RollingShadowSummary(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            description=self.description,
            amount=self.amount,
            priority=self.priority,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_shadow_summary(code: str, name: str) -> RollingShadowSummary:
    """Starts a rolling shadow summary in status draft."""
    return RollingShadowSummary(
        code=code,
        name=name,
        batch_size=0,
        description="",
        amount=0.0,
        priority=0,
        watermark=0,
        status=RollingShadowSummaryStatus.DRAFT,
    )


class RollingShadowSummaryStore(Protocol):
    """Keeps rolling shadow summaries by code."""

    def find(self, code: str) -> RollingShadowSummary | None: ...

    def save(self, item: RollingShadowSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingShadowSummary]: ...


@dataclass
class MemoryRollingShadowSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingShadowSummary]
    order: list[str]

    def find(self, code: str) -> RollingShadowSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingShadowSummary) -> None:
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

    def list(self) -> list[RollingShadowSummary]:
        out: list[RollingShadowSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_shadow_summary_store() -> RollingShadowSummaryStore:
    return MemoryRollingShadowSummaryStore(items={}, order=[])


@dataclass
class CachedRollingShadowSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingShadowSummaryStore
    entries: dict[str, RollingShadowSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingShadowSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingShadowSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingShadowSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingShadowSummary]:
        return self.inner.list()


def new_cached_rolling_shadow_summary_store(
    inner: MemoryRollingShadowSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollingShadowSummaryStore:
    return CachedRollingShadowSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingShadowSummaryQuery:
    """Selects rolling shadow summaries. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingShadowSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingShadowSummary]) -> list[RollingShadowSummary]:
        matched: list[RollingShadowSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_shadow_summaries(
    store: RollingShadowSummaryStore,
    query: RollingShadowSummaryQuery,
) -> list[RollingShadowSummary]:
    return query.apply(store.list())


@dataclass
class RollingShadowSummaryView:
    """How screens and exports show a rolling shadow summary."""

    code: str
    name: str
    batch_size: str
    description: str
    amount: str
    priority: str
    watermark_text: str
    status_label: str


def to_rolling_shadow_summary_view(item: RollingShadowSummary) -> RollingShadowSummaryView:
    return RollingShadowSummaryView(
        code=item.code,
        name=item.name,
        batch_size=str(item.batch_size),
        description=item.description,
        amount=format(item.amount, ".2f"),
        priority=str(item.priority),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_shadow_summary_views(items: list[RollingShadowSummary]) -> list[RollingShadowSummaryView]:
    views: list[RollingShadowSummaryView] = []
    for item in items:
        views.append(to_rolling_shadow_summary_view(item))
    return views


def sum_rolling_shadow_summary_view(view: RollingShadowSummaryView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_amount = float(view.amount)
    parsed_priority = int(view.priority)
    return float(parsed_batch_size) + parsed_amount + float(parsed_priority)


@dataclass
class RollingShadowSummaryReport:
    """Totals of rolling shadow summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_shadow_summary_report(
    title: str,
    items: list[RollingShadowSummary],
    clock: Clock,
) -> RollingShadowSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingShadowSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_shadow_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66720.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66720.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_shadow_summary_code(code: str) -> str:
    """Puts a rolling shadow summary code in its canonical RSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSS-"):
        return clean
    return f"RSS-{clean.replace(' ', '-')}"


def classify_rolling_shadow_summary(score: float) -> str:
    """Names the band a rolling shadow summary score falls in."""
    if score < 25.2:
        return "ok"
    if score < 33.5:
        return "low"
    return "medium"


def rolling_shadow_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
