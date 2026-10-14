"""Seasonal consumer lag claims: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalConsumerLagClaimStatus(StrEnum):
    """Where a seasonal consumer lag claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalConsumerLagClaim:
    """A seasonal consumer lag claim. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    sequence: int
    weight: float
    partition: str
    phone: str
    status: SeasonalConsumerLagClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsumerLagClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsumerLagClaimStatus) -> bool:
        match self.status:
            case SeasonalConsumerLagClaimStatus.REQUESTED:
                return next_ == SeasonalConsumerLagClaimStatus.EXPIRED
            case SeasonalConsumerLagClaimStatus.GRANTED:
                match next_:
                    case SeasonalConsumerLagClaimStatus.REVOKED:
                        return True
                return False
            case SeasonalConsumerLagClaimStatus.REVOKED:
                match next_:
                    case SeasonalConsumerLagClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsumerLagClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consumer lag claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.sequence) + float(self.row_count), 2)

    def copy(self) -> SeasonalConsumerLagClaim:
        return SeasonalConsumerLagClaim(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            sequence=self.sequence,
            weight=self.weight,
            partition=self.partition,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_consumer_lag_claim(code: str, label: str) -> SeasonalConsumerLagClaim:
    """Starts a seasonal consumer lag claim in status requested."""
    return SeasonalConsumerLagClaim(
        code=code,
        label=label,
        row_count=0,
        sequence=0,
        weight=0.0,
        partition="",
        phone="",
        status=SeasonalConsumerLagClaimStatus.REQUESTED,
    )


class SeasonalConsumerLagClaimStore(Protocol):
    """Keeps seasonal consumer lag claims by code."""

    def find(self, code: str) -> SeasonalConsumerLagClaim | None: ...

    def save(self, item: SeasonalConsumerLagClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsumerLagClaim]: ...


@dataclass
class MemorySeasonalConsumerLagClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsumerLagClaim]
    order: list[str]

    def find(self, code: str) -> SeasonalConsumerLagClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsumerLagClaim) -> None:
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

    def list(self) -> list[SeasonalConsumerLagClaim]:
        out: list[SeasonalConsumerLagClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consumer_lag_claim_store() -> SeasonalConsumerLagClaimStore:
    return MemorySeasonalConsumerLagClaimStore(items={}, order=[])


@dataclass
class CachedSeasonalConsumerLagClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsumerLagClaimStore
    entries: dict[str, SeasonalConsumerLagClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsumerLagClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsumerLagClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsumerLagClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsumerLagClaim]:
        return self.inner.list()


def new_cached_seasonal_consumer_lag_claim_store(
    inner: MemorySeasonalConsumerLagClaimStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsumerLagClaimStore:
    return CachedSeasonalConsumerLagClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsumerLagClaimQuery:
    """Selects seasonal consumer lag claims. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsumerLagClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsumerLagClaim]) -> list[SeasonalConsumerLagClaim]:
        matched: list[SeasonalConsumerLagClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consumer_lag_claims(
    store: SeasonalConsumerLagClaimStore,
    query: SeasonalConsumerLagClaimQuery,
) -> list[SeasonalConsumerLagClaim]:
    return query.apply(store.list())


@dataclass
class SeasonalConsumerLagClaimReport:
    """Totals of seasonal consumer lag claims by label."""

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


def build_seasonal_consumer_lag_claim_report(
    title: str,
    items: list[SeasonalConsumerLagClaim],
    clock: Clock,
) -> SeasonalConsumerLagClaimReport:
    groups: dict[str, list[SeasonalConsumerLagClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalConsumerLagClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalConsumerLagClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_seasonal_consumer_lag_claim_code(code: str) -> str:
    """Puts a seasonal consumer lag claim code in its canonical SCLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLC-"):
        return clean
    return f"SCLC-{clean.replace(' ', '-')}"


def classify_seasonal_consumer_lag_claim(score: float) -> str:
    """Names the band a seasonal consumer lag claim score falls in."""
    if score < 63.3:
        return "watch"
    if score < 95.4:
        return "critical"
    return "medium"


def seasonal_consumer_lag_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def seasonal_consumer_lag_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
