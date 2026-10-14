"""Regional profile entries: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_tier.fallback_profile_claim import (
    normalize_fallback_profile_claim_code,
)
from acme_data.domains.quality.profile.profile_tier.profile_target import ProfileTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalProfileEntryStatus(StrEnum):
    """Where a regional profile entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalProfileEntry:
    """One regional profile entry, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    priority: int
    description: str
    status: RegionalProfileEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalProfileEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalProfileEntryStatus) -> bool:
        match self.status:
            case RegionalProfileEntryStatus.OPEN:
                return next_ == RegionalProfileEntryStatus.IN_REVIEW
            case RegionalProfileEntryStatus.IN_REVIEW:
                match next_:
                    case RegionalProfileEntryStatus.RESOLVED | RegionalProfileEntryStatus.REOPENED:
                        return True
                return False
            case RegionalProfileEntryStatus.RESOLVED:
                match next_:
                    case RegionalProfileEntryStatus.REOPENED | RegionalProfileEntryStatus.ARCHIVED:
                        return True
                return False
            case RegionalProfileEntryStatus.REOPENED:
                match next_:
                    case RegionalProfileEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalProfileEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional profile entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> RegionalProfileEntry:
        return RegionalProfileEntry(
            code=self.code,
            name=self.name,
            channel=self.channel,
            priority=self.priority,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_profile_entry(code: str, name: str) -> RegionalProfileEntry:
    """Starts a regional profile entry in status open."""
    return RegionalProfileEntry(
        code=code,
        name=name,
        channel="",
        priority=0,
        description="",
        status=RegionalProfileEntryStatus.OPEN,
    )


class RegionalProfileEntryStore(Protocol):
    """Keeps regional profile entries by code."""

    def find(self, code: str) -> RegionalProfileEntry | None: ...

    def save(self, item: RegionalProfileEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalProfileEntry]: ...


@dataclass
class MemoryRegionalProfileEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalProfileEntry]
    order: list[str]

    def find(self, code: str) -> RegionalProfileEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalProfileEntry) -> None:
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

    def list(self) -> list[RegionalProfileEntry]:
        out: list[RegionalProfileEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_profile_entry_store() -> RegionalProfileEntryStore:
    return MemoryRegionalProfileEntryStore(items={}, order=[])


@dataclass
class CachedRegionalProfileEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalProfileEntryStore
    entries: dict[str, RegionalProfileEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalProfileEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalProfileEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalProfileEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalProfileEntry]:
        return self.inner.list()


def new_cached_regional_profile_entry_store(
    inner: MemoryRegionalProfileEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalProfileEntryStore:
    return CachedRegionalProfileEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalProfileEntryQuery:
    """Selects regional profile entries. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalProfileEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalProfileEntry]) -> list[RegionalProfileEntry]:
        matched: list[RegionalProfileEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_profile_entries(
    store: RegionalProfileEntryStore,
    query: RegionalProfileEntryQuery,
) -> list[RegionalProfileEntry]:
    return query.apply(store.list())


@dataclass
class RegionalProfileEntryView:
    """How screens and exports show a regional profile entry."""

    code: str
    name_text: str
    channel: str
    priority: str
    description: str
    status_label: str


def to_regional_profile_entry_view(item: RegionalProfileEntry) -> RegionalProfileEntryView:
    return RegionalProfileEntryView(
        code=truncate(item.code, 80),
        name_text=item.name,
        channel=item.channel,
        priority=str(item.priority),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_regional_profile_entry_views(items: list[RegionalProfileEntry]) -> list[RegionalProfileEntryView]:
    views: list[RegionalProfileEntryView] = []
    for item in items:
        views.append(to_regional_profile_entry_view(item))
    return views


def sum_regional_profile_entry_view(view: RegionalProfileEntryView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class RegionalProfileEntryReport:
    """Totals of regional profile entries by channel."""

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


def build_regional_profile_entry_report(
    title: str,
    items: list[RegionalProfileEntry],
    clock: Clock,
) -> RegionalProfileEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalProfileEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_profile_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_profile_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96526.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96526.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_profile_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-profile-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_profile_entry_code(code: str) -> str:
    """Puts a regional profile entry code in its canonical RPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPE-"):
        return clean
    return f"RPE-{clean.replace(' ', '-')}"


def summarize_profile_targets_for_entry(items: list[ProfileTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_regional_profile_entries_from_target(items: list[ProfileTarget]) -> list[RegionalProfileEntry]:
    out: list[RegionalProfileEntry] = []
    for item in items:
        derived = new_regional_profile_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_regional_profile_entry(item: RegionalProfileEntry) -> str:
    return normalize_fallback_profile_claim_code(item.code)
