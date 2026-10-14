"""Weighted dead letter manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDeadLetterManifestStatus(StrEnum):
    """Where a weighted dead letter manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedDeadLetterManifest:
    """A weighted dead letter manifest. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    label: str
    retries: int
    updated_at: int
    bytes_scanned: int
    amount: float
    summary: str
    status: WeightedDeadLetterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeadLetterManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeadLetterManifestStatus) -> bool:
        match self.status:
            case WeightedDeadLetterManifestStatus.PLANNED:
                return next_ == WeightedDeadLetterManifestStatus.SCHEDULED
            case WeightedDeadLetterManifestStatus.SCHEDULED:
                return next_ == WeightedDeadLetterManifestStatus.CANCELLED
            case WeightedDeadLetterManifestStatus.IN_PROGRESS:
                match next_:
                    case WeightedDeadLetterManifestStatus.COMPLETED | WeightedDeadLetterManifestStatus.CANCELLED:
                        return True
                return False
            case WeightedDeadLetterManifestStatus.COMPLETED:
                match next_:
                    case WeightedDeadLetterManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeadLetterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dead letter manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(self.amount - float(self.updated_at), 2)

    def copy(self) -> WeightedDeadLetterManifest:
        return WeightedDeadLetterManifest(
            code=self.code,
            title=self.title,
            channel=self.channel,
            label=self.label,
            retries=self.retries,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            amount=self.amount,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_dead_letter_manifest(code: str, title: str) -> WeightedDeadLetterManifest:
    """Starts a weighted dead letter manifest in status planned."""
    return WeightedDeadLetterManifest(
        code=code,
        title=title,
        channel="",
        label="",
        retries=0,
        updated_at=0,
        bytes_scanned=0,
        amount=0.0,
        summary="",
        status=WeightedDeadLetterManifestStatus.PLANNED,
    )


class WeightedDeadLetterManifestStore(Protocol):
    """Keeps weighted dead letter manifests by code."""

    def find(self, code: str) -> WeightedDeadLetterManifest | None: ...

    def save(self, item: WeightedDeadLetterManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeadLetterManifest]: ...


@dataclass
class MemoryWeightedDeadLetterManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeadLetterManifest]
    order: list[str]

    def find(self, code: str) -> WeightedDeadLetterManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeadLetterManifest) -> None:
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

    def list(self) -> list[WeightedDeadLetterManifest]:
        out: list[WeightedDeadLetterManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dead_letter_manifest_store() -> WeightedDeadLetterManifestStore:
    return MemoryWeightedDeadLetterManifestStore(items={}, order=[])


@dataclass
class CachedWeightedDeadLetterManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeadLetterManifestStore
    entries: dict[str, WeightedDeadLetterManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeadLetterManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeadLetterManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeadLetterManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeadLetterManifest]:
        return self.inner.list()


def new_cached_weighted_dead_letter_manifest_store(
    inner: MemoryWeightedDeadLetterManifestStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeadLetterManifestStore:
    return CachedWeightedDeadLetterManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeadLetterManifestQuery:
    """Selects weighted dead letter manifests. Empty fields match all."""

    channel: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeadLetterManifest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeadLetterManifest]) -> list[WeightedDeadLetterManifest]:
        matched: list[WeightedDeadLetterManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dead_letter_manifests(
    store: WeightedDeadLetterManifestStore,
    query: WeightedDeadLetterManifestQuery,
) -> list[WeightedDeadLetterManifest]:
    return query.apply(store.list())


class WeightedDeadLetterManifestStep(Protocol):
    """One step of the weighted dead letter manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float: ...


@dataclass
class WeightedDeadLetterManifestAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumWeightedDeadLetterManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedDeadLetterManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWeightedDeadLetterManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedDeadLetterManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelWeightedDeadLetterManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedDeadLetterManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedDeadLetterManifestEngine:
    """Runs the weighted dead letter manifest steps in order and keeps a trace of each."""

    steps: list[WeightedDeadLetterManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedDeadLetterManifest) -> float:
        current = item.effective_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDeadLetterManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_dead_letter_manifest_engine(flags: Registry) -> WeightedDeadLetterManifestEngine:
    return WeightedDeadLetterManifestEngine(
        steps=[WeightedDeadLetterManifestAmountOffsetAdjuster(weight=1.28), MinimumWeightedDeadLetterManifestAdjuster(minimum=5.2), TieredWeightedDeadLetterManifestAdjuster(bounds=[710.0, 2077.0, 9939.0], rates=[1.04, 1.11, 1.12]), FlaggedWeightedDeadLetterManifestAdjuster(flags=flags, flag="weighted-dead-letter-manifest-regional", percent=8.1), CapWeightedDeadLetterManifestAdjuster(cap=32652.0), ChannelWeightedDeadLetterManifestAdjuster(factors={"south": 1.28, "north": 1.24, "retail": 1.3})],
        trace=[],
        floor=1.7,
        ceiling=54961.9,
    )


@dataclass
class WeightedDeadLetterManifestReport:
    """Totals of weighted dead letter manifests by channel."""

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


def build_weighted_dead_letter_manifest_report(
    title: str,
    items: list[WeightedDeadLetterManifest],
    clock: Clock,
) -> WeightedDeadLetterManifestReport:
    groups: dict[str, list[WeightedDeadLetterManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedDeadLetterManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return WeightedDeadLetterManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_dead_letter_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def weighted_dead_letter_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27419.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27419.0:
            break
        spent += amount
        accepted += 1
    return accepted
