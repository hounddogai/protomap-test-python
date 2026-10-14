"""Manual incident profiles: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ManualIncidentProfileStatus(StrEnum):
    """Where a manual incident profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualIncidentProfile:
    """The record of a manual incident profile and its current status."""

    code: str
    title: str
    quantity: int
    category: str
    checksum: str
    country: str
    timezone: str
    starts_at: int
    duration_minutes: int
    contact_email: str
    column: str
    status: ManualIncidentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentProfileStatus) -> bool:
        match self.status:
            case ManualIncidentProfileStatus.PROPOSED:
                return next_ == ManualIncidentProfileStatus.APPROVED
            case ManualIncidentProfileStatus.APPROVED:
                match next_:
                    case ManualIncidentProfileStatus.WITHDRAWN:
                        return True
                return False
            case ManualIncidentProfileStatus.REJECTED:
                match next_:
                    case ManualIncidentProfileStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualIncidentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.quantity), 2)

    def copy(self) -> ManualIncidentProfile:
        return ManualIncidentProfile(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            category=self.category,
            checksum=self.checksum,
            country=self.country,
            timezone=self.timezone,
            starts_at=self.starts_at,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_incident_profile(code: str, title: str) -> ManualIncidentProfile:
    """Starts a manual incident profile in status proposed."""
    return ManualIncidentProfile(
        code=code,
        title=title,
        quantity=0,
        category="",
        checksum="",
        country="",
        timezone="",
        starts_at=0,
        duration_minutes=0,
        contact_email="",
        column="",
        status=ManualIncidentProfileStatus.PROPOSED,
    )


class ManualIncidentProfileStore(Protocol):
    """Keeps manual incident profiles by code."""

    def find(self, code: str) -> ManualIncidentProfile | None: ...

    def save(self, item: ManualIncidentProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIncidentProfile]: ...


@dataclass
class MemoryManualIncidentProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIncidentProfile]
    order: list[str]

    def find(self, code: str) -> ManualIncidentProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIncidentProfile) -> None:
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

    def list(self) -> list[ManualIncidentProfile]:
        out: list[ManualIncidentProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_incident_profile_store() -> ManualIncidentProfileStore:
    return MemoryManualIncidentProfileStore(items={}, order=[])


@dataclass
class CachedManualIncidentProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIncidentProfileStore
    entries: dict[str, ManualIncidentProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIncidentProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIncidentProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIncidentProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIncidentProfile]:
        return self.inner.list()


def new_cached_manual_incident_profile_store(
    inner: MemoryManualIncidentProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualIncidentProfileStore:
    return CachedManualIncidentProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIncidentProfileQuery:
    """Selects manual incident profiles. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIncidentProfile) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIncidentProfile]) -> list[ManualIncidentProfile]:
        matched: list[ManualIncidentProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_incident_profiles(
    store: ManualIncidentProfileStore,
    query: ManualIncidentProfileQuery,
) -> list[ManualIncidentProfile]:
    return query.apply(store.list())


@dataclass
class ManualIncidentProfileView:
    """How screens and exports show a manual incident profile."""

    code: str
    title: str
    quantity: str
    category_text: str
    checksum: str
    country: str
    timezone: str
    starts_at_text: str
    duration_minutes: str
    contact_email: str
    column: str
    status_label: str


def to_manual_incident_profile_view(item: ManualIncidentProfile) -> ManualIncidentProfileView:
    return ManualIncidentProfileView(
        code=item.code,
        title=item.title,
        quantity=str(item.quantity),
        category_text=item.category,
        checksum=truncate(item.checksum, 80),
        country=item.country,
        timezone=truncate(item.timezone, 40),
        starts_at_text=str(item.starts_at),
        duration_minutes=str(item.duration_minutes),
        contact_email=item.contact_email,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_profile_views(items: list[ManualIncidentProfile]) -> list[ManualIncidentProfileView]:
    views: list[ManualIncidentProfileView] = []
    for item in items:
        views.append(to_manual_incident_profile_view(item))
    return views


def sum_manual_incident_profile_view(view: ManualIncidentProfileView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_starts_at = int(view.starts_at_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_quantity) + float(parsed_starts_at) + float(parsed_duration_minutes)


def classify_manual_incident_profile(score: float) -> str:
    """Names the band a manual incident profile score falls in."""
    if score < 21.1:
        return "critical"
    if score < 64.6:
        return "elevated"
    if score < 68.1:
        return "low"
    if score < 82.0:
        return "ok"
    return "medium"


def manual_incident_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63845.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63845.0:
            break
        spent += amount
        accepted += 1
    return accepted
