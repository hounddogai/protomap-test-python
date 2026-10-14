"""Access request tiers: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.adjustment.purpose_profile import normalize_purpose_profile_code
from acme_data.domains.governance.purpose.adjustment.purpose_tier import PurposeTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestTierStatus(StrEnum):
    """Where a access request tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestTier:
    """A access request tier. Its code is unique within a tenant."""

    code: str
    title: str
    owner_team: str
    created_at: int
    checksum: str
    label: str
    status: AccessRequestTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestTierStatus) -> bool:
        match self.status:
            case AccessRequestTierStatus.CREATED:
                return next_ == AccessRequestTierStatus.VALIDATED or next_ == AccessRequestTierStatus.RETIRED
            case AccessRequestTierStatus.VALIDATED:
                return next_ == AccessRequestTierStatus.PUBLISHED or next_ == AccessRequestTierStatus.RETIRED
            case AccessRequestTierStatus.PUBLISHED:
                match next_:
                    case AccessRequestTierStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> AccessRequestTier:
        return AccessRequestTier(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            created_at=self.created_at,
            checksum=self.checksum,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_access_request_tier(code: str, title: str) -> AccessRequestTier:
    """Starts a access request tier in status created."""
    return AccessRequestTier(
        code=code,
        title=title,
        owner_team="",
        created_at=0,
        checksum="",
        label="",
        status=AccessRequestTierStatus.CREATED,
    )


class AccessRequestTierStore(Protocol):
    """Keeps access request tiers by code."""

    def find(self, code: str) -> AccessRequestTier | None: ...

    def save(self, item: AccessRequestTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestTier]: ...


@dataclass
class MemoryAccessRequestTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestTier]
    order: list[str]

    def find(self, code: str) -> AccessRequestTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestTier) -> None:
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

    def list(self) -> list[AccessRequestTier]:
        out: list[AccessRequestTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_tier_store() -> AccessRequestTierStore:
    return MemoryAccessRequestTierStore(items={}, order=[])


@dataclass
class CachedAccessRequestTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestTierStore
    entries: dict[str, AccessRequestTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestTier]:
        return self.inner.list()


def new_cached_access_request_tier_store(
    inner: MemoryAccessRequestTierStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestTierStore:
    return CachedAccessRequestTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AccessRequestTierQuery:
    """Selects access request tiers. Empty fields match all."""

    owner_team: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestTier]) -> list[AccessRequestTier]:
        matched: list[AccessRequestTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_tiers(
    store: AccessRequestTierStore,
    query: AccessRequestTierQuery,
) -> list[AccessRequestTier]:
    return query.apply(store.list())


@dataclass
class AccessRequestTierView:
    """How screens and exports show a access request tier."""

    code_text: str
    title: str
    owner_team_text: str
    created_at: str
    checksum: str
    label: str
    status_label: str


def to_access_request_tier_view(item: AccessRequestTier) -> AccessRequestTierView:
    return AccessRequestTierView(
        code_text=item.code,
        title=truncate(item.title, 120),
        owner_team_text=item.owner_team,
        created_at=str(item.created_at),
        checksum=item.checksum,
        label=truncate(item.label, 120),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_tier_views(items: list[AccessRequestTier]) -> list[AccessRequestTierView]:
    views: list[AccessRequestTierView] = []
    for item in items:
        views.append(to_access_request_tier_view(item))
    return views


def sum_access_request_tier_view(view: AccessRequestTierView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class AccessRequestTierReport:
    """Totals of access request tiers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_access_request_tier_report(
    title: str,
    items: list[AccessRequestTier],
    clock: Clock,
) -> AccessRequestTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def access_request_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_access_request_tier(score: float) -> str:
    """Names the band a access request tier score falls in."""
    if score < 8.5:
        return "low"
    if score < 48.1:
        return "elevated"
    if score < 53.8:
        return "medium"
    if score < 86.3:
        return "watch"
    return "minimal"


def normalize_access_request_tier_code(code: str) -> str:
    """Puts a access request tier code in its canonical ART- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ART-"):
        return clean
    return f"ART-{clean.replace(' ', '-')}"


def access_request_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_purpose_tiers_for_tier(items: list[PurposeTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_access_request_tiers_from_tier(items: list[PurposeTier]) -> list[AccessRequestTier]:
    out: list[AccessRequestTier] = []
    for item in items:
        derived = new_access_request_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_access_request_tier(item: AccessRequestTier) -> str:
    return normalize_purpose_profile_code(item.code)
