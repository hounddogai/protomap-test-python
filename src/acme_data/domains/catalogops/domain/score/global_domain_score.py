"""Global domain scores: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalDomainScoreStatus(StrEnum):
    """Where a global domain score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalDomainScore:
    """The record of a global domain score and its current status."""

    code: str
    title: str
    discount: float
    created_at: int
    duration_minutes: int
    status: GlobalDomainScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDomainScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalDomainScoreStatus) -> bool:
        match self.status:
            case GlobalDomainScoreStatus.REQUESTED:
                match next_:
                    case GlobalDomainScoreStatus.EXPIRED:
                        return True
                return False
            case GlobalDomainScoreStatus.GRANTED:
                match next_:
                    case GlobalDomainScoreStatus.REVOKED | GlobalDomainScoreStatus.EXPIRED:
                        return True
                return False
            case GlobalDomainScoreStatus.REVOKED:
                match next_:
                    case GlobalDomainScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalDomainScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global domain score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global domain score'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.discount * float(self.duration_minutes), 2)

    def copy(self) -> GlobalDomainScore:
        return GlobalDomainScore(
            code=self.code,
            title=self.title,
            discount=self.discount,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_domain_score(code: str, title: str) -> GlobalDomainScore:
    """Starts a global domain score in status requested."""
    return GlobalDomainScore(
        code=code,
        title=title,
        discount=0.0,
        created_at=0,
        duration_minutes=0,
        status=GlobalDomainScoreStatus.REQUESTED,
    )


class GlobalDomainScoreStore(Protocol):
    """Keeps global domain scores by code."""

    def find(self, code: str) -> GlobalDomainScore | None: ...

    def save(self, item: GlobalDomainScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalDomainScore]: ...


@dataclass
class MemoryGlobalDomainScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalDomainScore]
    order: list[str]

    def find(self, code: str) -> GlobalDomainScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalDomainScore) -> None:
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

    def list(self) -> list[GlobalDomainScore]:
        out: list[GlobalDomainScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_domain_score_store() -> GlobalDomainScoreStore:
    return MemoryGlobalDomainScoreStore(items={}, order=[])


@dataclass
class CachedGlobalDomainScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalDomainScoreStore
    entries: dict[str, GlobalDomainScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalDomainScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalDomainScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalDomainScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalDomainScore]:
        return self.inner.list()


def new_cached_global_domain_score_store(
    inner: MemoryGlobalDomainScoreStore,
    ttl: int,
    clock: Clock,
) -> GlobalDomainScoreStore:
    return CachedGlobalDomainScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalDomainScoreQuery:
    """Selects global domain scores. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalDomainScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalDomainScore]) -> list[GlobalDomainScore]:
        matched: list[GlobalDomainScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_domain_scores(
    store: GlobalDomainScoreStore,
    query: GlobalDomainScoreQuery,
) -> list[GlobalDomainScore]:
    return query.apply(store.list())


@dataclass
class GlobalDomainScoreReport:
    """Totals of global domain scores by title."""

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


def build_global_domain_score_report(
    title: str,
    items: list[GlobalDomainScore],
    clock: Clock,
) -> GlobalDomainScoreReport:
    groups: dict[str, list[GlobalDomainScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalDomainScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return GlobalDomainScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_domain_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-domain-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_domain_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_global_domain_score(score: float) -> str:
    """Names the band a global domain score score falls in."""
    if score < 2.7:
        return "low"
    if score < 76.3:
        return "critical"
    if score < 85.5:
        return "elevated"
    if score < 95.0:
        return "medium"
    return "minimal"
