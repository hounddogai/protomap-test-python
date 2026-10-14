"""Dead letter adjustments: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterAdjustmentStatus(StrEnum):
    """Where a dead letter adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterAdjustment:
    """The record of a dead letter adjustment and its current status."""

    code: str
    name: str
    freshness_hours: int
    grace_days: int
    window_days: int
    attempts: int
    rate: float
    status: DeadLetterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterAdjustmentStatus) -> bool:
        match self.status:
            case DeadLetterAdjustmentStatus.DRAFT:
                return next_ == DeadLetterAdjustmentStatus.CLOSED
            case DeadLetterAdjustmentStatus.PENDING:
                match next_:
                    case DeadLetterAdjustmentStatus.CLOSED:
                        return True
                return False
            case DeadLetterAdjustmentStatus.ACTIVE:
                match next_:
                    case DeadLetterAdjustmentStatus.SUSPENDED | DeadLetterAdjustmentStatus.CLOSED:
                        return True
                return False
            case DeadLetterAdjustmentStatus.SUSPENDED:
                return next_ == DeadLetterAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: DeadLetterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.attempts), 2)

    def copy(self) -> DeadLetterAdjustment:
        return DeadLetterAdjustment(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            grace_days=self.grace_days,
            window_days=self.window_days,
            attempts=self.attempts,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_adjustment(code: str, name: str) -> DeadLetterAdjustment:
    """Starts a dead letter adjustment in status draft."""
    return DeadLetterAdjustment(
        code=code,
        name=name,
        freshness_hours=0,
        grace_days=0,
        window_days=0,
        attempts=0,
        rate=0.0,
        status=DeadLetterAdjustmentStatus.DRAFT,
    )


class DeadLetterAdjustmentStore(Protocol):
    """Keeps dead letter adjustments by code."""

    def find(self, code: str) -> DeadLetterAdjustment | None: ...

    def save(self, item: DeadLetterAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterAdjustment]: ...


@dataclass
class MemoryDeadLetterAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterAdjustment]
    order: list[str]

    def find(self, code: str) -> DeadLetterAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterAdjustment) -> None:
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

    def list(self) -> list[DeadLetterAdjustment]:
        out: list[DeadLetterAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_adjustment_store() -> DeadLetterAdjustmentStore:
    return MemoryDeadLetterAdjustmentStore(items={}, order=[])


@dataclass
class CachedDeadLetterAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterAdjustmentStore
    entries: dict[str, DeadLetterAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterAdjustment]:
        return self.inner.list()


def new_cached_dead_letter_adjustment_store(
    inner: MemoryDeadLetterAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterAdjustmentStore:
    return CachedDeadLetterAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterAdjustmentQuery:
    """Selects dead letter adjustments. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterAdjustment]) -> list[DeadLetterAdjustment]:
        matched: list[DeadLetterAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_adjustments(
    store: DeadLetterAdjustmentStore,
    query: DeadLetterAdjustmentQuery,
) -> list[DeadLetterAdjustment]:
    return query.apply(store.list())


@dataclass
class DeadLetterAdjustmentView:
    """How screens and exports show a dead letter adjustment."""

    code_text: str
    name: str
    freshness_hours: str
    grace_days: str
    window_days: str
    attempts: str
    rate_text: str
    status_label: str


def to_dead_letter_adjustment_view(item: DeadLetterAdjustment) -> DeadLetterAdjustmentView:
    return DeadLetterAdjustmentView(
        code_text=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        grace_days=str(item.grace_days),
        window_days=str(item.window_days),
        attempts=str(item.attempts),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_adjustment_views(items: list[DeadLetterAdjustment]) -> list[DeadLetterAdjustmentView]:
    views: list[DeadLetterAdjustmentView] = []
    for item in items:
        views.append(to_dead_letter_adjustment_view(item))
    return views


def sum_dead_letter_adjustment_view(view: DeadLetterAdjustmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_grace_days = int(view.grace_days)
    parsed_window_days = int(view.window_days)
    return float(parsed_freshness_hours) + float(parsed_grace_days) + float(parsed_window_days)


@dataclass
class DeadLetterAdjustmentReport:
    """Totals of dead letter adjustments by name."""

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


def build_dead_letter_adjustment_report(
    title: str,
    items: list[DeadLetterAdjustment],
    clock: Clock,
) -> DeadLetterAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_dead_letter_adjustment_code(code: str) -> str:
    """Puts a dead letter adjustment code in its canonical DLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLA-"):
        return clean
    return f"DLA-{clean.replace(' ', '-')}"


def probe_dead_letter_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def dead_letter_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
