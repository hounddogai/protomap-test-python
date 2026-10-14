"""Weighted deployment entries: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.quota.deployment_checkpoint import DeploymentCheckpoint
from acme_data.domains.mlops.deployment.quota.regional_deployment_baseline import (
    regional_deployment_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDeploymentEntryStatus(StrEnum):
    """Where a weighted deployment entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedDeploymentEntry:
    """A weighted deployment entry. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    bytes_scanned: int
    created_at: int
    status: WeightedDeploymentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentEntryStatus) -> bool:
        match self.status:
            case WeightedDeploymentEntryStatus.PLANNED:
                match next_:
                    case WeightedDeploymentEntryStatus.IN_PROGRESS | WeightedDeploymentEntryStatus.CANCELLED:
                        return True
                return False
            case WeightedDeploymentEntryStatus.SCHEDULED:
                match next_:
                    case WeightedDeploymentEntryStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedDeploymentEntryStatus.IN_PROGRESS:
                match next_:
                    case WeightedDeploymentEntryStatus.COMPLETED | WeightedDeploymentEntryStatus.CANCELLED:
                        return True
                return False
            case WeightedDeploymentEntryStatus.COMPLETED:
                return next_ == WeightedDeploymentEntryStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedDeploymentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(float(self.created_at) + float(self.bytes_scanned), 2)

    def copy(self) -> WeightedDeploymentEntry:
        return WeightedDeploymentEntry(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_deployment_entry(code: str, label: str) -> WeightedDeploymentEntry:
    """Starts a weighted deployment entry in status planned."""
    return WeightedDeploymentEntry(
        code=code,
        label=label,
        accuracy=0.0,
        bytes_scanned=0,
        created_at=0,
        status=WeightedDeploymentEntryStatus.PLANNED,
    )


class WeightedDeploymentEntryStore(Protocol):
    """Keeps weighted deployment entries by code."""

    def find(self, code: str) -> WeightedDeploymentEntry | None: ...

    def save(self, item: WeightedDeploymentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentEntry]: ...


@dataclass
class MemoryWeightedDeploymentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentEntry]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentEntry) -> None:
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

    def list(self) -> list[WeightedDeploymentEntry]:
        out: list[WeightedDeploymentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_entry_store() -> WeightedDeploymentEntryStore:
    return MemoryWeightedDeploymentEntryStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentEntryStore
    entries: dict[str, WeightedDeploymentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentEntry]:
        return self.inner.list()


def new_cached_weighted_deployment_entry_store(
    inner: MemoryWeightedDeploymentEntryStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentEntryStore:
    return CachedWeightedDeploymentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentEntryQuery:
    """Selects weighted deployment entries. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentEntry]) -> list[WeightedDeploymentEntry]:
        matched: list[WeightedDeploymentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_entries(
    store: WeightedDeploymentEntryStore,
    query: WeightedDeploymentEntryQuery,
) -> list[WeightedDeploymentEntry]:
    return query.apply(store.list())


class WeightedDeploymentEntryAdjuster(Protocol):
    """One step of the weighted deployment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeploymentEntry, value: float) -> float: ...


@dataclass
class CapWeightedDeploymentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDeploymentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelWeightedDeploymentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedDeploymentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedDeploymentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDeploymentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDeploymentEntryEngine:
    """Runs the weighted deployment entry steps in order and keeps a trace of each."""

    steps: list[WeightedDeploymentEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedDeploymentEntry) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[WeightedDeploymentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_deployment_entry_engine(flags: Registry) -> WeightedDeploymentEntryEngine:
    return WeightedDeploymentEntryEngine(
        steps=[CapWeightedDeploymentEntryAdjuster(cap=30640.0), LabelWeightedDeploymentEntryAdjuster(factors={"central": 0.95, "online": 1.34}), FlaggedWeightedDeploymentEntryAdjuster(flags=flags, flag="weighted-deployment-entry-pending", percent=-5.6)],
        trace=[],
        floor=3.3,
        ceiling=58431.5,
    )


@dataclass
class WeightedDeploymentEntryView:
    """How screens and exports show a weighted deployment entry."""

    code_text: str
    label: str
    accuracy: str
    bytes_scanned: str
    created_at_text: str
    status_label: str


def to_weighted_deployment_entry_view(item: WeightedDeploymentEntry) -> WeightedDeploymentEntryView:
    return WeightedDeploymentEntryView(
        code_text=item.code,
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_deployment_entry_views(items: list[WeightedDeploymentEntry]) -> list[WeightedDeploymentEntryView]:
    views: list[WeightedDeploymentEntryView] = []
    for item in items:
        views.append(to_weighted_deployment_entry_view(item))
    return views


def sum_weighted_deployment_entry_view(view: WeightedDeploymentEntryView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_created_at = int(view.created_at_text)
    return parsed_accuracy + float(parsed_bytes_scanned) + float(parsed_created_at)


@dataclass
class WeightedDeploymentEntryReport:
    """Totals of weighted deployment entries by label."""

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


def build_weighted_deployment_entry_report(
    title: str,
    items: list[WeightedDeploymentEntry],
    clock: Clock,
) -> WeightedDeploymentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDeploymentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_deployment_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76181.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76181.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_deployment_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_weighted_deployment_entry_code(code: str) -> str:
    """Puts a weighted deployment entry code in its canonical WDE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDE-"):
        return clean
    return f"WDE-{clean.replace(' ', '-')}"


def summarize_deployment_checkpoints_for_entry(items: list[DeploymentCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_weighted_deployment_entries_from_checkpoint(
    items: list[DeploymentCheckpoint],
) -> list[WeightedDeploymentEntry]:
    out: list[WeightedDeploymentEntry] = []
    for item in items:
        derived = new_weighted_deployment_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_weighted_deployment_entry(item: WeightedDeploymentEntry) -> str:
    return regional_deployment_baseline_bucket(item.net_total())
