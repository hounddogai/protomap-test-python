"""Global schema manifests: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalSchemaManifestStatus(StrEnum):
    """Where a global schema manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalSchemaManifest:
    """The record of a global schema manifest and its current status."""

    code: str
    title: str
    limit: int
    pinned: bool
    sequence: int
    threshold: float
    margin: float
    archived: bool
    dataset_id: str
    segment: str
    active: bool
    status: GlobalSchemaManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaManifestStatus) -> bool:
        match self.status:
            case GlobalSchemaManifestStatus.IDLE:
                return next_ == GlobalSchemaManifestStatus.DRAINING
            case GlobalSchemaManifestStatus.WARMING:
                return next_ == GlobalSchemaManifestStatus.DRAINING or next_ == GlobalSchemaManifestStatus.STOPPED
            case GlobalSchemaManifestStatus.READY:
                return next_ == GlobalSchemaManifestStatus.DRAINING or next_ == GlobalSchemaManifestStatus.STOPPED
            case GlobalSchemaManifestStatus.DRAINING:
                return next_ == GlobalSchemaManifestStatus.STOPPED
        return False

    def move_to(self, next_: GlobalSchemaManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.sequence) * self.margin, 2)

    def copy(self) -> GlobalSchemaManifest:
        return GlobalSchemaManifest(
            code=self.code,
            title=self.title,
            limit=self.limit,
            pinned=self.pinned,
            sequence=self.sequence,
            threshold=self.threshold,
            margin=self.margin,
            archived=self.archived,
            dataset_id=self.dataset_id,
            segment=self.segment,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_schema_manifest(code: str, title: str) -> GlobalSchemaManifest:
    """Starts a global schema manifest in status idle."""
    return GlobalSchemaManifest(
        code=code,
        title=title,
        limit=0,
        pinned=False,
        sequence=0,
        threshold=0.0,
        margin=0.0,
        archived=False,
        dataset_id="",
        segment="",
        active=False,
        status=GlobalSchemaManifestStatus.IDLE,
    )


class GlobalSchemaManifestStore(Protocol):
    """Keeps global schema manifests by code."""

    def find(self, code: str) -> GlobalSchemaManifest | None: ...

    def save(self, item: GlobalSchemaManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchemaManifest]: ...


@dataclass
class MemoryGlobalSchemaManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchemaManifest]
    order: list[str]

    def find(self, code: str) -> GlobalSchemaManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchemaManifest) -> None:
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

    def list(self) -> list[GlobalSchemaManifest]:
        out: list[GlobalSchemaManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schema_manifest_store() -> GlobalSchemaManifestStore:
    return MemoryGlobalSchemaManifestStore(items={}, order=[])


@dataclass
class CachedGlobalSchemaManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchemaManifestStore
    entries: dict[str, GlobalSchemaManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchemaManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchemaManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchemaManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchemaManifest]:
        return self.inner.list()


def new_cached_global_schema_manifest_store(
    inner: MemoryGlobalSchemaManifestStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchemaManifestStore:
    return CachedGlobalSchemaManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalSchemaManifestQuery:
    """Selects global schema manifests. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchemaManifest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchemaManifest]) -> list[GlobalSchemaManifest]:
        matched: list[GlobalSchemaManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schema_manifests(
    store: GlobalSchemaManifestStore,
    query: GlobalSchemaManifestQuery,
) -> list[GlobalSchemaManifest]:
    return query.apply(store.list())


class GlobalSchemaManifestFactor(Protocol):
    """One step of the global schema manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float: ...


@dataclass
class RoundingGlobalSchemaManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalSchemaManifestMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapGlobalSchemaManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalSchemaManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentGlobalSchemaManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: GlobalSchemaManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalSchemaManifestEngine:
    """Runs the global schema manifest steps in order and keeps a trace of each."""

    steps: list[GlobalSchemaManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalSchemaManifest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalSchemaManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_schema_manifest_engine(flags: Registry) -> GlobalSchemaManifestEngine:
    return GlobalSchemaManifestEngine(
        steps=[RoundingGlobalSchemaManifestAdjuster(step=0.05), GlobalSchemaManifestMarginOffsetAdjuster(weight=0.37), CapGlobalSchemaManifestAdjuster(cap=21038.0), FlaggedGlobalSchemaManifestAdjuster(flags=flags, flag="global-schema-manifest-legacy", percent=-5.1), SegmentGlobalSchemaManifestAdjuster(factors={"central": 1.39, "south": 0.75, "retail": 0.91})],
        trace=[],
        floor=2.9,
        ceiling=87212.7,
    )


@dataclass
class GlobalSchemaManifestView:
    """How screens and exports show a global schema manifest."""

    code: str
    title: str
    limit: str
    pinned_text: str
    sequence: str
    threshold: str
    margin_text: str
    archived: str
    dataset_id_text: str
    segment: str
    active: str
    status_label: str


def to_global_schema_manifest_view(item: GlobalSchemaManifest) -> GlobalSchemaManifestView:
    return GlobalSchemaManifestView(
        code=truncate(item.code, 40),
        title=item.title,
        limit=str(item.limit),
        pinned_text=f"{item.pinned}",
        sequence=str(item.sequence),
        threshold=format(item.threshold, ".2f"),
        margin_text=format(item.margin, ".2f"),
        archived=f"{item.archived}",
        dataset_id_text=item.dataset_id,
        segment=item.segment,
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_global_schema_manifest_views(items: list[GlobalSchemaManifest]) -> list[GlobalSchemaManifestView]:
    views: list[GlobalSchemaManifestView] = []
    for item in items:
        views.append(to_global_schema_manifest_view(item))
    return views


def sum_global_schema_manifest_view(view: GlobalSchemaManifestView) -> float:
    parsed_limit = int(view.limit)
    parsed_sequence = int(view.sequence)
    parsed_threshold = float(view.threshold)
    return float(parsed_limit) + float(parsed_sequence) + parsed_threshold


@dataclass
class GlobalSchemaManifestReport:
    """Totals of global schema manifests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_global_schema_manifest_report(
    title: str,
    items: list[GlobalSchemaManifest],
    clock: Clock,
) -> GlobalSchemaManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalSchemaManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_schema_manifest(score: float) -> str:
    """Names the band a global schema manifest score falls in."""
    if score < 66.3:
        return "minimal"
    if score < 69.3:
        return "critical"
    if score < 70.6:
        return "high"
    return "ok"


def global_schema_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
