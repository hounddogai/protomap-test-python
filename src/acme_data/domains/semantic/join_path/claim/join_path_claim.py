"""Join path claims: the record, its stores, views, reports, and policies."""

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


class JoinPathClaimStatus(StrEnum):
    """Where a join path claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathClaim:
    """One join path claim, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    column: str
    approved: bool
    pinned: bool
    schema_version: int
    status: JoinPathClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathClaimStatus) -> bool:
        match self.status:
            case JoinPathClaimStatus.PLANNED:
                return next_ == JoinPathClaimStatus.COMPLETED
            case JoinPathClaimStatus.SCHEDULED:
                match next_:
                    case JoinPathClaimStatus.IN_PROGRESS | JoinPathClaimStatus.CANCELLED:
                        return True
                return False
            case JoinPathClaimStatus.IN_PROGRESS:
                return next_ == JoinPathClaimStatus.COMPLETED or next_ == JoinPathClaimStatus.CANCELLED
            case JoinPathClaimStatus.COMPLETED:
                return next_ == JoinPathClaimStatus.CANCELLED
        return False

    def move_to(self, next_: JoinPathClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> JoinPathClaim:
        return JoinPathClaim(
            code=self.code,
            label=self.label,
            segment=self.segment,
            column=self.column,
            approved=self.approved,
            pinned=self.pinned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_join_path_claim(code: str, label: str) -> JoinPathClaim:
    """Starts a join path claim in status planned."""
    return JoinPathClaim(
        code=code,
        label=label,
        segment="",
        column="",
        approved=False,
        pinned=False,
        schema_version=0,
        status=JoinPathClaimStatus.PLANNED,
    )


class JoinPathClaimStore(Protocol):
    """Keeps join path claims by code."""

    def find(self, code: str) -> JoinPathClaim | None: ...

    def save(self, item: JoinPathClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathClaim]: ...


@dataclass
class MemoryJoinPathClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathClaim]
    order: list[str]

    def find(self, code: str) -> JoinPathClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathClaim) -> None:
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

    def list(self) -> list[JoinPathClaim]:
        out: list[JoinPathClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_claim_store() -> JoinPathClaimStore:
    return MemoryJoinPathClaimStore(items={}, order=[])


@dataclass
class CachedJoinPathClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathClaimStore
    entries: dict[str, JoinPathClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathClaim]:
        return self.inner.list()


def new_cached_join_path_claim_store(inner: MemoryJoinPathClaimStore, ttl: int, clock: Clock) -> JoinPathClaimStore:
    return CachedJoinPathClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathClaimQuery:
    """Selects join path claims. Empty fields match all."""

    segment: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathClaim]) -> list[JoinPathClaim]:
        matched: list[JoinPathClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_claims(store: JoinPathClaimStore, query: JoinPathClaimQuery) -> list[JoinPathClaim]:
    return query.apply(store.list())


@dataclass
class JoinPathClaimView:
    """How screens and exports show a join path claim."""

    code: str
    label: str
    segment: str
    column: str
    approved: str
    pinned_text: str
    schema_version: str
    status_label: str


def to_join_path_claim_view(item: JoinPathClaim) -> JoinPathClaimView:
    return JoinPathClaimView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        segment=truncate(item.segment, 40),
        column=item.column,
        approved=f"{item.approved}",
        pinned_text=f"{item.pinned}",
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_claim_views(items: list[JoinPathClaim]) -> list[JoinPathClaimView]:
    views: list[JoinPathClaimView] = []
    for item in items:
        views.append(to_join_path_claim_view(item))
    return views


def sum_join_path_claim_view(view: JoinPathClaimView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class JoinPathClaimReport:
    """Totals of join path claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_join_path_claim_report(title: str, items: list[JoinPathClaim], clock: Clock) -> JoinPathClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_join_path_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def join_path_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80082.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80082.0:
            break
        spent += amount
        accepted += 1
    return accepted
