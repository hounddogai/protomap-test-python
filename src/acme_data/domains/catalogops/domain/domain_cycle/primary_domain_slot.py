"""Primary domain slots: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDomainSlotStatus(StrEnum):
    """Where a primary domain slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryDomainSlot:
    """A primary domain slot. Its code is unique within a tenant."""

    code: str
    title: str
    capacity: int
    summary: str
    reviewer: str
    contact_email: str
    country: str
    description: str
    status: PrimaryDomainSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDomainSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryDomainSlotStatus) -> bool:
        match self.status:
            case PrimaryDomainSlotStatus.PROPOSED:
                match next_:
                    case PrimaryDomainSlotStatus.APPROVED | PrimaryDomainSlotStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryDomainSlotStatus.APPROVED:
                return next_ == PrimaryDomainSlotStatus.WITHDRAWN
            case PrimaryDomainSlotStatus.REJECTED:
                return next_ == PrimaryDomainSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryDomainSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary domain slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> PrimaryDomainSlot:
        return PrimaryDomainSlot(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            summary=self.summary,
            reviewer=self.reviewer,
            contact_email=self.contact_email,
            country=self.country,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_domain_slot(code: str, title: str) -> PrimaryDomainSlot:
    """Starts a primary domain slot in status proposed."""
    return PrimaryDomainSlot(
        code=code,
        title=title,
        capacity=0,
        summary="",
        reviewer="",
        contact_email="",
        country="",
        description="",
        status=PrimaryDomainSlotStatus.PROPOSED,
    )


class PrimaryDomainSlotStore(Protocol):
    """Keeps primary domain slots by code."""

    def find(self, code: str) -> PrimaryDomainSlot | None: ...

    def save(self, item: PrimaryDomainSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDomainSlot]: ...


@dataclass
class MemoryPrimaryDomainSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDomainSlot]
    order: list[str]

    def find(self, code: str) -> PrimaryDomainSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDomainSlot) -> None:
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

    def list(self) -> list[PrimaryDomainSlot]:
        out: list[PrimaryDomainSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_domain_slot_store() -> PrimaryDomainSlotStore:
    return MemoryPrimaryDomainSlotStore(items={}, order=[])


@dataclass
class CachedPrimaryDomainSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDomainSlotStore
    entries: dict[str, PrimaryDomainSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDomainSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDomainSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDomainSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDomainSlot]:
        return self.inner.list()


def new_cached_primary_domain_slot_store(
    inner: MemoryPrimaryDomainSlotStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDomainSlotStore:
    return CachedPrimaryDomainSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryDomainSlotQuery:
    """Selects primary domain slots. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDomainSlot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDomainSlot]) -> list[PrimaryDomainSlot]:
        matched: list[PrimaryDomainSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_domain_slots(
    store: PrimaryDomainSlotStore,
    query: PrimaryDomainSlotQuery,
) -> list[PrimaryDomainSlot]:
    return query.apply(store.list())


@dataclass
class PrimaryDomainSlotView:
    """How screens and exports show a primary domain slot."""

    code_text: str
    title: str
    capacity: str
    summary_text: str
    reviewer: str
    contact_email_text: str
    country_text: str
    description: str
    status_label: str


def to_primary_domain_slot_view(item: PrimaryDomainSlot) -> PrimaryDomainSlotView:
    return PrimaryDomainSlotView(
        code_text=item.code,
        title=truncate(item.title, 120),
        capacity=str(item.capacity),
        summary_text=item.summary,
        reviewer=truncate(item.reviewer, 40),
        contact_email_text=item.contact_email,
        country_text=item.country,
        description=truncate(item.description, 80),
        status_label=f"{item.status}".upper(),
    )


def to_primary_domain_slot_views(items: list[PrimaryDomainSlot]) -> list[PrimaryDomainSlotView]:
    views: list[PrimaryDomainSlotView] = []
    for item in items:
        views.append(to_primary_domain_slot_view(item))
    return views


def sum_primary_domain_slot_view(view: PrimaryDomainSlotView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class PrimaryDomainSlotReport:
    """Totals of primary domain slots by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_domain_slot_report(
    title: str,
    items: list[PrimaryDomainSlot],
    clock: Clock,
) -> PrimaryDomainSlotReport:
    groups: dict[str, list[PrimaryDomainSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryDomainSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryDomainSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_domain_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_domain_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_domain_slot(score: float) -> str:
    """Names the band a primary domain slot score falls in."""
    if score < 56.5:
        return "critical"
    if score < 58.4:
        return "watch"
    if score < 69.5:
        return "elevated"
    return "medium"


def primary_domain_slot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
