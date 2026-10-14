"""Weighted export manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExportManifestStatus(StrEnum):
    """Where a weighted export manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedExportManifest:
    """A weighted export manifest as the export team keeps it."""

    code: str
    label: str
    retries: int
    category: str
    batch_size: int
    active: bool
    reviewer: str
    quantity: int
    status: WeightedExportManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedExportManifestStatus) -> bool:
        match self.status:
            case WeightedExportManifestStatus.CREATED:
                match next_:
                    case WeightedExportManifestStatus.PUBLISHED | WeightedExportManifestStatus.RETIRED:
                        return True
                return False
            case WeightedExportManifestStatus.VALIDATED:
                match next_:
                    case WeightedExportManifestStatus.PUBLISHED | WeightedExportManifestStatus.RETIRED:
                        return True
                return False
            case WeightedExportManifestStatus.PUBLISHED:
                match next_:
                    case WeightedExportManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExportManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.retries) + float(self.batch_size), 2)

    def copy(self) -> WeightedExportManifest:
        return WeightedExportManifest(
            code=self.code,
            label=self.label,
            retries=self.retries,
            category=self.category,
            batch_size=self.batch_size,
            active=self.active,
            reviewer=self.reviewer,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_weighted_export_manifest(code: str, label: str) -> WeightedExportManifest:
    """Starts a weighted export manifest in status created."""
    return WeightedExportManifest(
        code=code,
        label=label,
        retries=0,
        category="",
        batch_size=0,
        active=False,
        reviewer="",
        quantity=0,
        status=WeightedExportManifestStatus.CREATED,
    )


class WeightedExportManifestStore(Protocol):
    """Keeps weighted export manifests by code."""

    def find(self, code: str) -> WeightedExportManifest | None: ...

    def save(self, item: WeightedExportManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExportManifest]: ...


@dataclass
class MemoryWeightedExportManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExportManifest]
    order: list[str]

    def find(self, code: str) -> WeightedExportManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExportManifest) -> None:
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

    def list(self) -> list[WeightedExportManifest]:
        out: list[WeightedExportManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_export_manifest_store() -> WeightedExportManifestStore:
    return MemoryWeightedExportManifestStore(items={}, order=[])


@dataclass
class CachedWeightedExportManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExportManifestStore
    entries: dict[str, WeightedExportManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExportManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExportManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExportManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExportManifest]:
        return self.inner.list()


def new_cached_weighted_export_manifest_store(
    inner: MemoryWeightedExportManifestStore,
    ttl: int,
    clock: Clock,
) -> WeightedExportManifestStore:
    return CachedWeightedExportManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExportManifestQuery:
    """Selects weighted export manifests. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExportManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExportManifest]) -> list[WeightedExportManifest]:
        matched: list[WeightedExportManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_export_manifests(
    store: WeightedExportManifestStore,
    query: WeightedExportManifestQuery,
) -> list[WeightedExportManifest]:
    return query.apply(store.list())


class WeightedExportManifestStep(Protocol):
    """One step of the weighted export manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExportManifest, value: float) -> float: ...


@dataclass
class MinimumWeightedExportManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExportManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedExportManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExportManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedExportManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExportManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedExportManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedExportManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExportManifestQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: WeightedExportManifest, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class WeightedExportManifestEngine:
    """Runs the weighted export manifest steps in order and keeps a trace of each."""

    steps: list[WeightedExportManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedExportManifest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[WeightedExportManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_export_manifest_engine(flags: Registry) -> WeightedExportManifestEngine:
    return WeightedExportManifestEngine(
        steps=[MinimumWeightedExportManifestAdjuster(minimum=44.5), RoundingWeightedExportManifestAdjuster(step=0.1), PercentWeightedExportManifestAdjuster(percent=6.2), FlaggedWeightedExportManifestAdjuster(flags=flags, flag="weighted-export-manifest-legacy", percent=-2.8), WeightedExportManifestQuantityOffsetAdjuster(weight=1.64)],
        trace=[],
        floor=1.5,
        ceiling=89131.4,
    )


@dataclass
class WeightedExportManifestReport:
    """Totals of weighted export manifests by category."""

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


def build_weighted_export_manifest_report(
    title: str,
    items: list[WeightedExportManifest],
    clock: Clock,
) -> WeightedExportManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExportManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_export_manifest(score: float) -> str:
    """Names the band a weighted export manifest score falls in."""
    if score < 43.8:
        return "minimal"
    if score < 52.0:
        return "critical"
    if score < 94.7:
        return "low"
    return "elevated"


def weighted_export_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_export_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
