"""Manual feature view reservations: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualFeatureViewReservationStatus(StrEnum):
    """Where a manual feature view reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualFeatureViewReservation:
    """A manual feature view reservation. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    currency: str
    archived: bool
    status: ManualFeatureViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualFeatureViewReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualFeatureViewReservationStatus) -> bool:
        match self.status:
            case ManualFeatureViewReservationStatus.CREATED:
                match next_:
                    case ManualFeatureViewReservationStatus.VALIDATED | ManualFeatureViewReservationStatus.PUBLISHED:
                        return True
                return False
            case ManualFeatureViewReservationStatus.VALIDATED:
                match next_:
                    case ManualFeatureViewReservationStatus.PUBLISHED:
                        return True
                return False
            case ManualFeatureViewReservationStatus.PUBLISHED:
                match next_:
                    case ManualFeatureViewReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualFeatureViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual feature view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> ManualFeatureViewReservation:
        return ManualFeatureViewReservation(
            code=self.code,
            label=self.label,
            budget=self.budget,
            currency=self.currency,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_feature_view_reservation(code: str, label: str) -> ManualFeatureViewReservation:
    """Starts a manual feature view reservation in status created."""
    return ManualFeatureViewReservation(
        code=code,
        label=label,
        budget=0.0,
        currency="",
        archived=False,
        status=ManualFeatureViewReservationStatus.CREATED,
    )


class ManualFeatureViewReservationStore(Protocol):
    """Keeps manual feature view reservations by code."""

    def find(self, code: str) -> ManualFeatureViewReservation | None: ...

    def save(self, item: ManualFeatureViewReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualFeatureViewReservation]: ...


@dataclass
class MemoryManualFeatureViewReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualFeatureViewReservation]
    order: list[str]

    def find(self, code: str) -> ManualFeatureViewReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualFeatureViewReservation) -> None:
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

    def list(self) -> list[ManualFeatureViewReservation]:
        out: list[ManualFeatureViewReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_feature_view_reservation_store() -> ManualFeatureViewReservationStore:
    return MemoryManualFeatureViewReservationStore(items={}, order=[])


@dataclass
class CachedManualFeatureViewReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualFeatureViewReservationStore
    entries: dict[str, ManualFeatureViewReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualFeatureViewReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualFeatureViewReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualFeatureViewReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualFeatureViewReservation]:
        return self.inner.list()


def new_cached_manual_feature_view_reservation_store(
    inner: MemoryManualFeatureViewReservationStore,
    ttl: int,
    clock: Clock,
) -> ManualFeatureViewReservationStore:
    return CachedManualFeatureViewReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualFeatureViewReservationQuery:
    """Selects manual feature view reservations. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualFeatureViewReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualFeatureViewReservation]) -> list[ManualFeatureViewReservation]:
        matched: list[ManualFeatureViewReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_feature_view_reservations(
    store: ManualFeatureViewReservationStore,
    query: ManualFeatureViewReservationQuery,
) -> list[ManualFeatureViewReservation]:
    return query.apply(store.list())


@dataclass
class ManualFeatureViewReservationReport:
    """Totals of manual feature view reservations by label."""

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


def build_manual_feature_view_reservation_report(
    title: str,
    items: list[ManualFeatureViewReservation],
    clock: Clock,
) -> ManualFeatureViewReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualFeatureViewReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_feature_view_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def manual_feature_view_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_feature_view_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_manual_feature_view_reservation(score: float) -> str:
    """Names the band a manual feature view reservation score falls in."""
    if score < 10.3:
        return "critical"
    if score < 58.6:
        return "low"
    return "elevated"
