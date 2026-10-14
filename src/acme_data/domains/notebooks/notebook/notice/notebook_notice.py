"""Notebook notices: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookNoticeStatus(StrEnum):
    """Where a notebook notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookNotice:
    """A notebook notice. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    phone: str
    minimum: float
    cost: float
    column: str
    status: NotebookNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookNoticeStatus) -> bool:
        match self.status:
            case NotebookNoticeStatus.IDLE:
                match next_:
                    case NotebookNoticeStatus.STOPPED:
                        return True
                return False
            case NotebookNoticeStatus.WARMING:
                return next_ == NotebookNoticeStatus.READY or next_ == NotebookNoticeStatus.DRAINING
            case NotebookNoticeStatus.READY:
                match next_:
                    case NotebookNoticeStatus.DRAINING | NotebookNoticeStatus.STOPPED:
                        return True
                return False
            case NotebookNoticeStatus.DRAINING:
                match next_:
                    case NotebookNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(self.minimum * self.cost, 2)

    def copy(self) -> NotebookNotice:
        return NotebookNotice(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            phone=self.phone,
            minimum=self.minimum,
            cost=self.cost,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_notice(code: str, title: str) -> NotebookNotice:
    """Starts a notebook notice in status idle."""
    return NotebookNotice(
        code=code,
        title=title,
        timezone="",
        phone="",
        minimum=0.0,
        cost=0.0,
        column="",
        status=NotebookNoticeStatus.IDLE,
    )


class NotebookNoticeStore(Protocol):
    """Keeps notebook notices by code."""

    def find(self, code: str) -> NotebookNotice | None: ...

    def save(self, item: NotebookNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookNotice]: ...


@dataclass
class MemoryNotebookNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookNotice]
    order: list[str]

    def find(self, code: str) -> NotebookNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookNotice) -> None:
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

    def list(self) -> list[NotebookNotice]:
        out: list[NotebookNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_notice_store() -> NotebookNoticeStore:
    return MemoryNotebookNoticeStore(items={}, order=[])


@dataclass
class CachedNotebookNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookNoticeStore
    entries: dict[str, NotebookNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookNotice]:
        return self.inner.list()


def new_cached_notebook_notice_store(
    inner: MemoryNotebookNoticeStore,
    ttl: int,
    clock: Clock,
) -> NotebookNoticeStore:
    return CachedNotebookNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookNoticeQuery:
    """Selects notebook notices. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookNotice]) -> list[NotebookNotice]:
        matched: list[NotebookNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_notices(store: NotebookNoticeStore, query: NotebookNoticeQuery) -> list[NotebookNotice]:
    return query.apply(store.list())


@dataclass
class NotebookNoticeView:
    """How screens and exports show a notebook notice."""

    code_text: str
    title: str
    timezone_text: str
    phone: str
    minimum_text: str
    cost: str
    column: str
    status_label: str


def to_notebook_notice_view(item: NotebookNotice) -> NotebookNoticeView:
    return NotebookNoticeView(
        code_text=item.code,
        title=truncate(item.title, 80),
        timezone_text=item.timezone,
        phone=item.phone,
        minimum_text=format(item.minimum, ".2f"),
        cost=format(item.cost, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_notebook_notice_views(items: list[NotebookNotice]) -> list[NotebookNoticeView]:
    views: list[NotebookNoticeView] = []
    for item in items:
        views.append(to_notebook_notice_view(item))
    return views


def sum_notebook_notice_view(view: NotebookNoticeView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_cost = float(view.cost)
    return parsed_minimum + parsed_cost


@dataclass
class NotebookNoticeReport:
    """Totals of notebook notices by title."""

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


def build_notebook_notice_report(title: str, items: list[NotebookNotice], clock: Clock) -> NotebookNoticeReport:
    groups: dict[str, list[NotebookNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return NotebookNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def notebook_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_notebook_notice(score: float) -> str:
    """Names the band a notebook notice score falls in."""
    if score < 5.0:
        return "medium"
    if score < 36.3:
        return "critical"
    if score < 37.8:
        return "elevated"
    if score < 82.2:
        return "watch"
    return "low"


def notebook_notice_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_notebook_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
