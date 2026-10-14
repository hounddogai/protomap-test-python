"""Tiered training run manifests: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredTrainingRunManifestStatus(StrEnum):
    """Where a tiered training run manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredTrainingRunManifest:
    """One tiered training run manifest, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    margin: float
    source: str
    threshold: float
    floor_value: float
    status: TieredTrainingRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTrainingRunManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredTrainingRunManifestStatus) -> bool:
        match self.status:
            case TieredTrainingRunManifestStatus.OPEN:
                match next_:
                    case TieredTrainingRunManifestStatus.REOPENED:
                        return True
                return False
            case TieredTrainingRunManifestStatus.IN_REVIEW:
                match next_:
                    case TieredTrainingRunManifestStatus.REOPENED:
                        return True
                return False
            case TieredTrainingRunManifestStatus.RESOLVED:
                match next_:
                    case TieredTrainingRunManifestStatus.REOPENED | TieredTrainingRunManifestStatus.ARCHIVED:
                        return True
                return False
            case TieredTrainingRunManifestStatus.REOPENED:
                match next_:
                    case TieredTrainingRunManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTrainingRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered training run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(self.floor_value * float(self.revision), 2)

    def copy(self) -> TieredTrainingRunManifest:
        return TieredTrainingRunManifest(
            code=self.code,
            name=self.name,
            revision=self.revision,
            margin=self.margin,
            source=self.source,
            threshold=self.threshold,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_training_run_manifest(code: str, name: str) -> TieredTrainingRunManifest:
    """Starts a tiered training run manifest in status open."""
    return TieredTrainingRunManifest(
        code=code,
        name=name,
        revision=0,
        margin=0.0,
        source="",
        threshold=0.0,
        floor_value=0.0,
        status=TieredTrainingRunManifestStatus.OPEN,
    )


class TieredTrainingRunManifestStore(Protocol):
    """Keeps tiered training run manifests by code."""

    def find(self, code: str) -> TieredTrainingRunManifest | None: ...

    def save(self, item: TieredTrainingRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTrainingRunManifest]: ...


@dataclass
class MemoryTieredTrainingRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTrainingRunManifest]
    order: list[str]

    def find(self, code: str) -> TieredTrainingRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTrainingRunManifest) -> None:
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

    def list(self) -> list[TieredTrainingRunManifest]:
        out: list[TieredTrainingRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_training_run_manifest_store() -> TieredTrainingRunManifestStore:
    return MemoryTieredTrainingRunManifestStore(items={}, order=[])


@dataclass
class CachedTieredTrainingRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTrainingRunManifestStore
    entries: dict[str, TieredTrainingRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTrainingRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTrainingRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTrainingRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTrainingRunManifest]:
        return self.inner.list()


def new_cached_tiered_training_run_manifest_store(
    inner: MemoryTieredTrainingRunManifestStore,
    ttl: int,
    clock: Clock,
) -> TieredTrainingRunManifestStore:
    return CachedTieredTrainingRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredTrainingRunManifestQuery:
    """Selects tiered training run manifests. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTrainingRunManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTrainingRunManifest]) -> list[TieredTrainingRunManifest]:
        matched: list[TieredTrainingRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_training_run_manifests(
    store: TieredTrainingRunManifestStore,
    query: TieredTrainingRunManifestQuery,
) -> list[TieredTrainingRunManifest]:
    return query.apply(store.list())


@dataclass
class TieredTrainingRunManifestView:
    """How screens and exports show a tiered training run manifest."""

    code: str
    name: str
    revision_text: str
    margin: str
    source: str
    threshold: str
    floor_value_text: str
    status_label: str


def to_tiered_training_run_manifest_view(item: TieredTrainingRunManifest) -> TieredTrainingRunManifestView:
    return TieredTrainingRunManifestView(
        code=item.code,
        name=truncate(item.name, 64),
        revision_text=str(item.revision),
        margin=format(item.margin, ".2f"),
        source=item.source,
        threshold=format(item.threshold, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_training_run_manifest_views(
    items: list[TieredTrainingRunManifest],
) -> list[TieredTrainingRunManifestView]:
    views: list[TieredTrainingRunManifestView] = []
    for item in items:
        views.append(to_tiered_training_run_manifest_view(item))
    return views


def sum_tiered_training_run_manifest_view(view: TieredTrainingRunManifestView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_margin = float(view.margin)
    parsed_threshold = float(view.threshold)
    return float(parsed_revision) + parsed_margin + parsed_threshold


@dataclass
class TieredTrainingRunManifestReport:
    """Totals of tiered training run manifests by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_training_run_manifest_report(
    title: str,
    items: list[TieredTrainingRunManifest],
    clock: Clock,
) -> TieredTrainingRunManifestReport:
    groups: dict[str, list[TieredTrainingRunManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredTrainingRunManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return TieredTrainingRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_training_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_tiered_training_run_manifest(score: float) -> str:
    """Names the band a tiered training run manifest score falls in."""
    if score < 24.1:
        return "critical"
    if score < 36.6:
        return "high"
    return "medium"


def tiered_training_run_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_training_run_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37474.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37474.0:
            break
        spent += amount
        accepted += 1
    return accepted
