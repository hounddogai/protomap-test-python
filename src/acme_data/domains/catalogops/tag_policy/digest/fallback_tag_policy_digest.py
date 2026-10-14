"""Fallback tag policy digests: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_ledger.global_tag_policy_ledger import GlobalTagPolicyLedger
from acme_data.domains.catalogops.tag_policy.policy_ledger.seasonal_tag_policy_budget import (
    seasonal_tag_policy_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTagPolicyDigestStatus(StrEnum):
    """Where a fallback tag policy digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackTagPolicyDigest:
    """The record of a fallback tag policy digest and its current status."""

    code: str
    name: str
    minimum: float
    title: str
    quantity: int
    sequence: int
    created_at: int
    batch_size: int
    maximum: float
    source: str
    attributes: dict[str, str]
    status: FallbackTagPolicyDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTagPolicyDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackTagPolicyDigestStatus) -> bool:
        match self.status:
            case FallbackTagPolicyDigestStatus.DRAFT:
                return next_ == FallbackTagPolicyDigestStatus.ACTIVE or next_ == FallbackTagPolicyDigestStatus.CLOSED
            case FallbackTagPolicyDigestStatus.PENDING:
                return next_ == FallbackTagPolicyDigestStatus.SUSPENDED
            case FallbackTagPolicyDigestStatus.ACTIVE:
                match next_:
                    case FallbackTagPolicyDigestStatus.SUSPENDED | FallbackTagPolicyDigestStatus.CLOSED:
                        return True
                return False
            case FallbackTagPolicyDigestStatus.SUSPENDED:
                return next_ == FallbackTagPolicyDigestStatus.CLOSED
        return False

    def move_to(self, next_: FallbackTagPolicyDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback tag policy digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback tag policy digest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.created_at) - float(self.batch_size), 2)

    def copy(self) -> FallbackTagPolicyDigest:
        return FallbackTagPolicyDigest(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            title=self.title,
            quantity=self.quantity,
            sequence=self.sequence,
            created_at=self.created_at,
            batch_size=self.batch_size,
            maximum=self.maximum,
            source=self.source,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_tag_policy_digest(code: str, name: str) -> FallbackTagPolicyDigest:
    """Starts a fallback tag policy digest in status draft."""
    return FallbackTagPolicyDigest(
        code=code,
        name=name,
        minimum=0.0,
        title="",
        quantity=0,
        sequence=0,
        created_at=0,
        batch_size=0,
        maximum=0.0,
        source="",
        attributes={},
        status=FallbackTagPolicyDigestStatus.DRAFT,
    )


class FallbackTagPolicyDigestStore(Protocol):
    """Keeps fallback tag policy digests by code."""

    def find(self, code: str) -> FallbackTagPolicyDigest | None: ...

    def save(self, item: FallbackTagPolicyDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTagPolicyDigest]: ...


@dataclass
class MemoryFallbackTagPolicyDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTagPolicyDigest]
    order: list[str]

    def find(self, code: str) -> FallbackTagPolicyDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTagPolicyDigest) -> None:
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

    def list(self) -> list[FallbackTagPolicyDigest]:
        out: list[FallbackTagPolicyDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_tag_policy_digest_store() -> FallbackTagPolicyDigestStore:
    return MemoryFallbackTagPolicyDigestStore(items={}, order=[])


@dataclass
class CachedFallbackTagPolicyDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTagPolicyDigestStore
    entries: dict[str, FallbackTagPolicyDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTagPolicyDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTagPolicyDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTagPolicyDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTagPolicyDigest]:
        return self.inner.list()


def new_cached_fallback_tag_policy_digest_store(
    inner: MemoryFallbackTagPolicyDigestStore,
    ttl: int,
    clock: Clock,
) -> FallbackTagPolicyDigestStore:
    return CachedFallbackTagPolicyDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTagPolicyDigestQuery:
    """Selects fallback tag policy digests. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTagPolicyDigest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTagPolicyDigest]) -> list[FallbackTagPolicyDigest]:
        matched: list[FallbackTagPolicyDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_tag_policy_digests(
    store: FallbackTagPolicyDigestStore,
    query: FallbackTagPolicyDigestQuery,
) -> list[FallbackTagPolicyDigest]:
    return query.apply(store.list())


@dataclass
class FallbackTagPolicyDigestReport:
    """Totals of fallback tag policy digests by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_tag_policy_digest_report(
    title: str,
    items: list[FallbackTagPolicyDigest],
    clock: Clock,
) -> FallbackTagPolicyDigestReport:
    groups: dict[str, list[FallbackTagPolicyDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackTagPolicyDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return FallbackTagPolicyDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_tag_policy_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_tag_policy_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_tag_policy_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_global_tag_policy_ledgers_for_digest(items: list[GlobalTagPolicyLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_fallback_tag_policy_digests_from_ledger(
    items: list[GlobalTagPolicyLedger],
) -> list[FallbackTagPolicyDigest]:
    out: list[FallbackTagPolicyDigest] = []
    for item in items:
        derived = new_fallback_tag_policy_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_fallback_tag_policy_digest(item: FallbackTagPolicyDigest) -> str:
    return seasonal_tag_policy_budget_bucket(item.adjusted_total())
