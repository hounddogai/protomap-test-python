"""Regional storage tier agreements: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalStorageTierAgreementStatus(StrEnum):
    """Where a regional storage tier agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalStorageTierAgreement:
    """A regional storage tier agreement as the storage tier team keeps it."""

    code: str
    label: str
    country: str
    column: str
    attributes: dict[str, str]
    partition: str
    bytes_scanned: int
    name: str
    status: RegionalStorageTierAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStorageTierAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalStorageTierAgreementStatus) -> bool:
        match self.status:
            case RegionalStorageTierAgreementStatus.OPEN:
                return next_ == RegionalStorageTierAgreementStatus.RESOLVED
            case RegionalStorageTierAgreementStatus.IN_REVIEW:
                return next_ == RegionalStorageTierAgreementStatus.REOPENED or next_ == RegionalStorageTierAgreementStatus.ARCHIVED
            case RegionalStorageTierAgreementStatus.RESOLVED:
                match next_:
                    case RegionalStorageTierAgreementStatus.REOPENED:
                        return True
                return False
            case RegionalStorageTierAgreementStatus.REOPENED:
                return next_ == RegionalStorageTierAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalStorageTierAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional storage tier agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> RegionalStorageTierAgreement:
        return RegionalStorageTierAgreement(
            code=self.code,
            label=self.label,
            country=self.country,
            column=self.column,
            attributes=self.attributes,
            partition=self.partition,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_storage_tier_agreement(code: str, label: str) -> RegionalStorageTierAgreement:
    """Starts a regional storage tier agreement in status open."""
    return RegionalStorageTierAgreement(
        code=code,
        label=label,
        country="",
        column="",
        attributes={},
        partition="",
        bytes_scanned=0,
        name="",
        status=RegionalStorageTierAgreementStatus.OPEN,
    )


class RegionalStorageTierAgreementStore(Protocol):
    """Keeps regional storage tier agreements by code."""

    def find(self, code: str) -> RegionalStorageTierAgreement | None: ...

    def save(self, item: RegionalStorageTierAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalStorageTierAgreement]: ...


@dataclass
class MemoryRegionalStorageTierAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalStorageTierAgreement]
    order: list[str]

    def find(self, code: str) -> RegionalStorageTierAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalStorageTierAgreement) -> None:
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

    def list(self) -> list[RegionalStorageTierAgreement]:
        out: list[RegionalStorageTierAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_storage_tier_agreement_store() -> RegionalStorageTierAgreementStore:
    return MemoryRegionalStorageTierAgreementStore(items={}, order=[])


@dataclass
class CachedRegionalStorageTierAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalStorageTierAgreementStore
    entries: dict[str, RegionalStorageTierAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalStorageTierAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalStorageTierAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalStorageTierAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalStorageTierAgreement]:
        return self.inner.list()


def new_cached_regional_storage_tier_agreement_store(
    inner: MemoryRegionalStorageTierAgreementStore,
    ttl: int,
    clock: Clock,
) -> RegionalStorageTierAgreementStore:
    return CachedRegionalStorageTierAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalStorageTierAgreementQuery:
    """Selects regional storage tier agreements. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalStorageTierAgreement) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalStorageTierAgreement]) -> list[RegionalStorageTierAgreement]:
        matched: list[RegionalStorageTierAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_storage_tier_agreements(
    store: RegionalStorageTierAgreementStore,
    query: RegionalStorageTierAgreementQuery,
) -> list[RegionalStorageTierAgreement]:
    return query.apply(store.list())


@dataclass
class RegionalStorageTierAgreementView:
    """How screens and exports show a regional storage tier agreement."""

    code: str
    label_text: str
    country: str
    column: str
    partition_text: str
    bytes_scanned: str
    name_text: str
    status_label: str


def to_regional_storage_tier_agreement_view(item: RegionalStorageTierAgreement) -> RegionalStorageTierAgreementView:
    return RegionalStorageTierAgreementView(
        code=item.code,
        label_text=item.label,
        country=item.country,
        column=item.column,
        partition_text=item.partition,
        bytes_scanned=str(item.bytes_scanned),
        name_text=truncate(item.name, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_storage_tier_agreement_views(
    items: list[RegionalStorageTierAgreement],
) -> list[RegionalStorageTierAgreementView]:
    views: list[RegionalStorageTierAgreementView] = []
    for item in items:
        views.append(to_regional_storage_tier_agreement_view(item))
    return views


def sum_regional_storage_tier_agreement_view(view: RegionalStorageTierAgreementView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class RegionalStorageTierAgreementReport:
    """Totals of regional storage tier agreements by country."""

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


def build_regional_storage_tier_agreement_report(
    title: str,
    items: list[RegionalStorageTierAgreement],
    clock: Clock,
) -> RegionalStorageTierAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalStorageTierAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_storage_tier_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_regional_storage_tier_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
