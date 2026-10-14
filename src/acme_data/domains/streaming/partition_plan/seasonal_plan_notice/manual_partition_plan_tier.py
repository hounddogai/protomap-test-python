"""Manual partition plan tiers: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualPartitionPlanTierStatus(StrEnum):
    """Where a manual partition plan tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualPartitionPlanTier:
    """The record of a manual partition plan tier and its current status."""

    code: str
    label: str
    minimum: float
    watermark: int
    tags: list[str]
    batch_size: int
    status: ManualPartitionPlanTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPartitionPlanTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualPartitionPlanTierStatus) -> bool:
        match self.status:
            case ManualPartitionPlanTierStatus.OPEN:
                match next_:
                    case ManualPartitionPlanTierStatus.IN_REVIEW:
                        return True
                return False
            case ManualPartitionPlanTierStatus.IN_REVIEW:
                match next_:
                    case ManualPartitionPlanTierStatus.RESOLVED | ManualPartitionPlanTierStatus.REOPENED:
                        return True
                return False
            case ManualPartitionPlanTierStatus.RESOLVED:
                match next_:
                    case ManualPartitionPlanTierStatus.REOPENED | ManualPartitionPlanTierStatus.ARCHIVED:
                        return True
                return False
            case ManualPartitionPlanTierStatus.REOPENED:
                return next_ == ManualPartitionPlanTierStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualPartitionPlanTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual partition plan tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual partition plan tier'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.watermark) - self.minimum, 2)

    def copy(self) -> ManualPartitionPlanTier:
        return ManualPartitionPlanTier(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            watermark=self.watermark,
            tags=self.tags,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_partition_plan_tier(code: str, label: str) -> ManualPartitionPlanTier:
    """Starts a manual partition plan tier in status open."""
    return ManualPartitionPlanTier(
        code=code,
        label=label,
        minimum=0.0,
        watermark=0,
        tags=[],
        batch_size=0,
        status=ManualPartitionPlanTierStatus.OPEN,
    )


class ManualPartitionPlanTierStore(Protocol):
    """Keeps manual partition plan tiers by code."""

    def find(self, code: str) -> ManualPartitionPlanTier | None: ...

    def save(self, item: ManualPartitionPlanTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPartitionPlanTier]: ...


@dataclass
class MemoryManualPartitionPlanTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPartitionPlanTier]
    order: list[str]

    def find(self, code: str) -> ManualPartitionPlanTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPartitionPlanTier) -> None:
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

    def list(self) -> list[ManualPartitionPlanTier]:
        out: list[ManualPartitionPlanTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_partition_plan_tier_store() -> ManualPartitionPlanTierStore:
    return MemoryManualPartitionPlanTierStore(items={}, order=[])


@dataclass
class CachedManualPartitionPlanTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPartitionPlanTierStore
    entries: dict[str, ManualPartitionPlanTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPartitionPlanTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPartitionPlanTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPartitionPlanTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPartitionPlanTier]:
        return self.inner.list()


def new_cached_manual_partition_plan_tier_store(
    inner: MemoryManualPartitionPlanTierStore,
    ttl: int,
    clock: Clock,
) -> ManualPartitionPlanTierStore:
    return CachedManualPartitionPlanTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPartitionPlanTierQuery:
    """Selects manual partition plan tiers. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPartitionPlanTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPartitionPlanTier]) -> list[ManualPartitionPlanTier]:
        matched: list[ManualPartitionPlanTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_partition_plan_tiers(
    store: ManualPartitionPlanTierStore,
    query: ManualPartitionPlanTierQuery,
) -> list[ManualPartitionPlanTier]:
    return query.apply(store.list())


@dataclass
class ManualPartitionPlanTierReport:
    """Totals of manual partition plan tiers by label."""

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


def build_manual_partition_plan_tier_report(
    title: str,
    items: list[ManualPartitionPlanTier],
    clock: Clock,
) -> ManualPartitionPlanTierReport:
    groups: dict[str, list[ManualPartitionPlanTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualPartitionPlanTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return ManualPartitionPlanTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_partition_plan_tier_code(code: str) -> str:
    """Puts a manual partition plan tier code in its canonical MPPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPPT-"):
        return clean
    return f"MPPT-{clean.replace(' ', '-')}"


def classify_manual_partition_plan_tier(score: float) -> str:
    """Names the band a manual partition plan tier score falls in."""
    if score < 29.3:
        return "watch"
    if score < 67.3:
        return "minimal"
    if score < 68.2:
        return "ok"
    return "low"
