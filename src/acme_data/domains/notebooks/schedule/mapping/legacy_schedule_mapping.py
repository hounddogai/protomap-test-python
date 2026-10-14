"""Legacy schedule mappings: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyScheduleMappingStatus(StrEnum):
    """Where a legacy schedule mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyScheduleMapping:
    """One legacy schedule mapping, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    category: str
    null_ratio: float
    revision: int
    row_count: int
    label: str
    sequence: int
    column: str
    status: LegacyScheduleMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyScheduleMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyScheduleMappingStatus) -> bool:
        match self.status:
            case LegacyScheduleMappingStatus.IDLE:
                return next_ == LegacyScheduleMappingStatus.DRAINING
            case LegacyScheduleMappingStatus.WARMING:
                match next_:
                    case LegacyScheduleMappingStatus.DRAINING | LegacyScheduleMappingStatus.STOPPED:
                        return True
                return False
            case LegacyScheduleMappingStatus.READY:
                return next_ == LegacyScheduleMappingStatus.DRAINING
            case LegacyScheduleMappingStatus.DRAINING:
                match next_:
                    case LegacyScheduleMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyScheduleMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy schedule mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(float(self.revision) - float(self.sequence), 2)

    def copy(self) -> LegacyScheduleMapping:
        return LegacyScheduleMapping(
            code=self.code,
            name=self.name,
            approved=self.approved,
            category=self.category,
            null_ratio=self.null_ratio,
            revision=self.revision,
            row_count=self.row_count,
            label=self.label,
            sequence=self.sequence,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_schedule_mapping(code: str, name: str) -> LegacyScheduleMapping:
    """Starts a legacy schedule mapping in status idle."""
    return LegacyScheduleMapping(
        code=code,
        name=name,
        approved=False,
        category="",
        null_ratio=0.0,
        revision=0,
        row_count=0,
        label="",
        sequence=0,
        column="",
        status=LegacyScheduleMappingStatus.IDLE,
    )


class LegacyScheduleMappingStore(Protocol):
    """Keeps legacy schedule mappings by code."""

    def find(self, code: str) -> LegacyScheduleMapping | None: ...

    def save(self, item: LegacyScheduleMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyScheduleMapping]: ...


@dataclass
class MemoryLegacyScheduleMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyScheduleMapping]
    order: list[str]

    def find(self, code: str) -> LegacyScheduleMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyScheduleMapping) -> None:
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

    def list(self) -> list[LegacyScheduleMapping]:
        out: list[LegacyScheduleMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_schedule_mapping_store() -> LegacyScheduleMappingStore:
    return MemoryLegacyScheduleMappingStore(items={}, order=[])


@dataclass
class CachedLegacyScheduleMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyScheduleMappingStore
    entries: dict[str, LegacyScheduleMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyScheduleMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyScheduleMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyScheduleMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyScheduleMapping]:
        return self.inner.list()


def new_cached_legacy_schedule_mapping_store(
    inner: MemoryLegacyScheduleMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyScheduleMappingStore:
    return CachedLegacyScheduleMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyScheduleMappingQuery:
    """Selects legacy schedule mappings. Empty fields match all."""

    category: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyScheduleMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyScheduleMapping]) -> list[LegacyScheduleMapping]:
        matched: list[LegacyScheduleMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_schedule_mappings(
    store: LegacyScheduleMappingStore,
    query: LegacyScheduleMappingQuery,
) -> list[LegacyScheduleMapping]:
    return query.apply(store.list())


@dataclass
class LegacyScheduleMappingReport:
    """Totals of legacy schedule mappings by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_schedule_mapping_report(
    title: str,
    items: list[LegacyScheduleMapping],
    clock: Clock,
) -> LegacyScheduleMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyScheduleMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_schedule_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_schedule_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_schedule_mapping_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
