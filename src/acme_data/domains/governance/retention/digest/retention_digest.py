"""Retention digests: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.mapping.masking_rule_mapping import (
    normalize_masking_rule_mapping_code,
)
from acme_data.domains.governance.masking_rule.mapping.masking_rule_request import MaskingRuleRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionDigestStatus(StrEnum):
    """Where a retention digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionDigest:
    """One retention digest, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    quantity: int
    cost: float
    status: RetentionDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionDigestStatus) -> bool:
        match self.status:
            case RetentionDigestStatus.PROPOSED:
                match next_:
                    case RetentionDigestStatus.APPROVED:
                        return True
                return False
            case RetentionDigestStatus.APPROVED:
                return next_ == RetentionDigestStatus.REJECTED or next_ == RetentionDigestStatus.WITHDRAWN
            case RetentionDigestStatus.REJECTED:
                match next_:
                    case RetentionDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'retention digest'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.quantity) + self.cost, 2)

    def copy(self) -> RetentionDigest:
        return RetentionDigest(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            quantity=self.quantity,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_retention_digest(code: str, label: str) -> RetentionDigest:
    """Starts a retention digest in status proposed."""
    return RetentionDigest(
        code=code,
        label=label,
        contact_email="",
        quantity=0,
        cost=0.0,
        status=RetentionDigestStatus.PROPOSED,
    )


class RetentionDigestStore(Protocol):
    """Keeps retention digests by code."""

    def find(self, code: str) -> RetentionDigest | None: ...

    def save(self, item: RetentionDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionDigest]: ...


@dataclass
class MemoryRetentionDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionDigest]
    order: list[str]

    def find(self, code: str) -> RetentionDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionDigest) -> None:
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

    def list(self) -> list[RetentionDigest]:
        out: list[RetentionDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_digest_store() -> RetentionDigestStore:
    return MemoryRetentionDigestStore(items={}, order=[])


@dataclass
class CachedRetentionDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionDigestStore
    entries: dict[str, RetentionDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionDigest]:
        return self.inner.list()


def new_cached_retention_digest_store(
    inner: MemoryRetentionDigestStore,
    ttl: int,
    clock: Clock,
) -> RetentionDigestStore:
    return CachedRetentionDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionDigestQuery:
    """Selects retention digests. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionDigest]) -> list[RetentionDigest]:
        matched: list[RetentionDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_digests(store: RetentionDigestStore, query: RetentionDigestQuery) -> list[RetentionDigest]:
    return query.apply(store.list())


@dataclass
class RetentionDigestView:
    """How screens and exports show a retention digest."""

    code: str
    label: str
    contact_email_text: str
    quantity: str
    cost_text: str
    status_label: str


def to_retention_digest_view(item: RetentionDigest) -> RetentionDigestView:
    return RetentionDigestView(
        code=item.code,
        label=item.label,
        contact_email_text=item.contact_email,
        quantity=str(item.quantity),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_retention_digest_views(items: list[RetentionDigest]) -> list[RetentionDigestView]:
    views: list[RetentionDigestView] = []
    for item in items:
        views.append(to_retention_digest_view(item))
    return views


def sum_retention_digest_view(view: RetentionDigestView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_cost = float(view.cost_text)
    return float(parsed_quantity) + parsed_cost


def classify_retention_digest(score: float) -> str:
    """Names the band a retention digest score falls in."""
    if score < 11.9:
        return "low"
    if score < 20.6:
        return "medium"
    if score < 71.0:
        return "high"
    if score < 84.8:
        return "watch"
    return "critical"


def probe_retention_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_masking_rule_requests_for_digest(items: list[MaskingRuleRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_retention_digests_from_request(items: list[MaskingRuleRequest]) -> list[RetentionDigest]:
    out: list[RetentionDigest] = []
    for item in items:
        derived = new_retention_digest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_retention_digest(item: RetentionDigest) -> str:
    return normalize_masking_rule_mapping_code(item.code)
