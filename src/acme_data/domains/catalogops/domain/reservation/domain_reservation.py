"""Domain reservations: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.schedule.classification_cycle import ClassificationCycle
from acme_data.domains.catalogops.classification.schedule.classification_manifest import (
    classification_manifest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainReservationStatus(StrEnum):
    """Where a domain reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainReservation:
    """A domain reservation. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    maximum: float
    name: str
    owner_id: str
    external_ref: str
    phone: str
    status: DomainReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainReservationStatus) -> bool:
        match self.status:
            case DomainReservationStatus.OPEN:
                return next_ == DomainReservationStatus.ARCHIVED
            case DomainReservationStatus.IN_REVIEW:
                return next_ == DomainReservationStatus.RESOLVED
            case DomainReservationStatus.RESOLVED:
                match next_:
                    case DomainReservationStatus.ARCHIVED:
                        return True
                return False
            case DomainReservationStatus.REOPENED:
                return next_ == DomainReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> DomainReservation:
        return DomainReservation(
            code=self.code,
            title=self.title,
            channel=self.channel,
            maximum=self.maximum,
            name=self.name,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_domain_reservation(code: str, title: str) -> DomainReservation:
    """Starts a domain reservation in status open."""
    return DomainReservation(
        code=code,
        title=title,
        channel="",
        maximum=0.0,
        name="",
        owner_id="",
        external_ref="",
        phone="",
        status=DomainReservationStatus.OPEN,
    )


class DomainReservationStore(Protocol):
    """Keeps domain reservations by code."""

    def find(self, code: str) -> DomainReservation | None: ...

    def save(self, item: DomainReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainReservation]: ...


@dataclass
class MemoryDomainReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainReservation]
    order: list[str]

    def find(self, code: str) -> DomainReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainReservation) -> None:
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

    def list(self) -> list[DomainReservation]:
        out: list[DomainReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_reservation_store() -> DomainReservationStore:
    return MemoryDomainReservationStore(items={}, order=[])


@dataclass
class CachedDomainReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainReservationStore
    entries: dict[str, DomainReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainReservation]:
        return self.inner.list()


def new_cached_domain_reservation_store(
    inner: MemoryDomainReservationStore,
    ttl: int,
    clock: Clock,
) -> DomainReservationStore:
    return CachedDomainReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainReservationQuery:
    """Selects domain reservations. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainReservation]) -> list[DomainReservation]:
        matched: list[DomainReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_reservations(
    store: DomainReservationStore,
    query: DomainReservationQuery,
) -> list[DomainReservation]:
    return query.apply(store.list())


@dataclass
class DomainReservationView:
    """How screens and exports show a domain reservation."""

    code: str
    title_text: str
    channel_text: str
    maximum: str
    name: str
    owner_id: str
    external_ref: str
    phone: str
    status_label: str


def to_domain_reservation_view(item: DomainReservation) -> DomainReservationView:
    return DomainReservationView(
        code=item.code,
        title_text=item.title,
        channel_text=truncate(item.channel, 120),
        maximum=format(item.maximum, ".2f"),
        name=truncate(item.name, 120),
        owner_id=truncate(item.owner_id, 40),
        external_ref=truncate(item.external_ref, 64),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_domain_reservation_views(items: list[DomainReservation]) -> list[DomainReservationView]:
    views: list[DomainReservationView] = []
    for item in items:
        views.append(to_domain_reservation_view(item))
    return views


def sum_domain_reservation_view(view: DomainReservationView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class DomainReservationReport:
    """Totals of domain reservations by channel."""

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


def build_domain_reservation_report(
    title: str,
    items: list[DomainReservation],
    clock: Clock,
) -> DomainReservationReport:
    groups: dict[str, list[DomainReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DomainReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def domain_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_domain_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def domain_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_classification_cycles_for_reservation(items: list[ClassificationCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_domain_reservations_from_cycle(items: list[ClassificationCycle]) -> list[DomainReservation]:
    out: list[DomainReservation] = []
    for item in items:
        derived = new_domain_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_domain_reservation(item: DomainReservation) -> str:
    return classification_manifest_bucket(item.measured_value())
