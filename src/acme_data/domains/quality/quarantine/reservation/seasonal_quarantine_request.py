"""Seasonal quarantine requests: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_budget.global_profile_record import (
    normalize_global_profile_record_code,
)
from acme_data.domains.quality.profile.profile_budget.profile_claim import ProfileClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQuarantineRequestStatus(StrEnum):
    """Where a seasonal quarantine request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalQuarantineRequest:
    """A seasonal quarantine request. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    schema_version: int
    feature_name: str
    margin: float
    maximum: float
    duration_minutes: int
    status: SeasonalQuarantineRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQuarantineRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQuarantineRequestStatus) -> bool:
        match self.status:
            case SeasonalQuarantineRequestStatus.PLANNED:
                return next_ == SeasonalQuarantineRequestStatus.CANCELLED
            case SeasonalQuarantineRequestStatus.SCHEDULED:
                match next_:
                    case SeasonalQuarantineRequestStatus.COMPLETED:
                        return True
                return False
            case SeasonalQuarantineRequestStatus.IN_PROGRESS:
                return next_ == SeasonalQuarantineRequestStatus.CANCELLED
            case SeasonalQuarantineRequestStatus.COMPLETED:
                match next_:
                    case SeasonalQuarantineRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQuarantineRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal quarantine request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.maximum - float(self.capacity), 2)

    def copy(self) -> SeasonalQuarantineRequest:
        return SeasonalQuarantineRequest(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            schema_version=self.schema_version,
            feature_name=self.feature_name,
            margin=self.margin,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_quarantine_request(code: str, name: str) -> SeasonalQuarantineRequest:
    """Starts a seasonal quarantine request in status planned."""
    return SeasonalQuarantineRequest(
        code=code,
        name=name,
        capacity=0,
        schema_version=0,
        feature_name="",
        margin=0.0,
        maximum=0.0,
        duration_minutes=0,
        status=SeasonalQuarantineRequestStatus.PLANNED,
    )


class SeasonalQuarantineRequestStore(Protocol):
    """Keeps seasonal quarantine requests by code."""

    def find(self, code: str) -> SeasonalQuarantineRequest | None: ...

    def save(self, item: SeasonalQuarantineRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQuarantineRequest]: ...


@dataclass
class MemorySeasonalQuarantineRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQuarantineRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalQuarantineRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQuarantineRequest) -> None:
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

    def list(self) -> list[SeasonalQuarantineRequest]:
        out: list[SeasonalQuarantineRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_quarantine_request_store() -> SeasonalQuarantineRequestStore:
    return MemorySeasonalQuarantineRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalQuarantineRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQuarantineRequestStore
    entries: dict[str, SeasonalQuarantineRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQuarantineRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQuarantineRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQuarantineRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQuarantineRequest]:
        return self.inner.list()


def new_cached_seasonal_quarantine_request_store(
    inner: MemorySeasonalQuarantineRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQuarantineRequestStore:
    return CachedSeasonalQuarantineRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQuarantineRequestQuery:
    """Selects seasonal quarantine requests. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQuarantineRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQuarantineRequest]) -> list[SeasonalQuarantineRequest]:
        matched: list[SeasonalQuarantineRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_quarantine_requests(
    store: SeasonalQuarantineRequestStore,
    query: SeasonalQuarantineRequestQuery,
) -> list[SeasonalQuarantineRequest]:
    return query.apply(store.list())


@dataclass
class SeasonalQuarantineRequestView:
    """How screens and exports show a seasonal quarantine request."""

    code: str
    name_text: str
    capacity_text: str
    schema_version_text: str
    feature_name: str
    margin: str
    maximum: str
    duration_minutes: str
    status_label: str


def to_seasonal_quarantine_request_view(item: SeasonalQuarantineRequest) -> SeasonalQuarantineRequestView:
    return SeasonalQuarantineRequestView(
        code=item.code,
        name_text=item.name,
        capacity_text=str(item.capacity),
        schema_version_text=str(item.schema_version),
        feature_name=item.feature_name,
        margin=format(item.margin, ".2f"),
        maximum=format(item.maximum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_quarantine_request_views(
    items: list[SeasonalQuarantineRequest],
) -> list[SeasonalQuarantineRequestView]:
    views: list[SeasonalQuarantineRequestView] = []
    for item in items:
        views.append(to_seasonal_quarantine_request_view(item))
    return views


def sum_seasonal_quarantine_request_view(view: SeasonalQuarantineRequestView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_schema_version = int(view.schema_version_text)
    parsed_margin = float(view.margin)
    return float(parsed_capacity) + float(parsed_schema_version) + parsed_margin


@dataclass
class SeasonalQuarantineRequestReport:
    """Totals of seasonal quarantine requests by name."""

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


def build_seasonal_quarantine_request_report(
    title: str,
    items: list[SeasonalQuarantineRequest],
    clock: Clock,
) -> SeasonalQuarantineRequestReport:
    groups: dict[str, list[SeasonalQuarantineRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalQuarantineRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return SeasonalQuarantineRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_quarantine_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44447.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44447.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_quarantine_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_profile_claims_for_request(items: list[ProfileClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_seasonal_quarantine_requests_from_claim(items: list[ProfileClaim]) -> list[SeasonalQuarantineRequest]:
    out: list[SeasonalQuarantineRequest] = []
    for item in items:
        derived = new_seasonal_quarantine_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_seasonal_quarantine_request(item: SeasonalQuarantineRequest) -> str:
    return normalize_global_profile_record_code(item.code)
