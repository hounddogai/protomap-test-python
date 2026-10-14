"""Global export mappings: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalExportMappingStatus(StrEnum):
    """Where a global export mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalExportMapping:
    """The record of a global export mapping and its current status."""

    code: str
    label: str
    source: str
    pinned: bool
    threshold: float
    priority: int
    owner_id: str
    freshness_hours: int
    sample_rate: float
    bytes_scanned: int
    status: GlobalExportMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExportMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalExportMappingStatus) -> bool:
        match self.status:
            case GlobalExportMappingStatus.DRAFT:
                match next_:
                    case GlobalExportMappingStatus.PENDING | GlobalExportMappingStatus.SUSPENDED:
                        return True
                return False
            case GlobalExportMappingStatus.PENDING:
                return next_ == GlobalExportMappingStatus.SUSPENDED
            case GlobalExportMappingStatus.ACTIVE:
                match next_:
                    case GlobalExportMappingStatus.SUSPENDED:
                        return True
                return False
            case GlobalExportMappingStatus.SUSPENDED:
                return next_ == GlobalExportMappingStatus.CLOSED
        return False

    def move_to(self, next_: GlobalExportMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global export mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global export mapping'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.priority) + float(self.freshness_hours), 2)

    def copy(self) -> GlobalExportMapping:
        return GlobalExportMapping(
            code=self.code,
            label=self.label,
            source=self.source,
            pinned=self.pinned,
            threshold=self.threshold,
            priority=self.priority,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_export_mapping(code: str, label: str) -> GlobalExportMapping:
    """Starts a global export mapping in status draft."""
    return GlobalExportMapping(
        code=code,
        label=label,
        source="",
        pinned=False,
        threshold=0.0,
        priority=0,
        owner_id="",
        freshness_hours=0,
        sample_rate=0.0,
        bytes_scanned=0,
        status=GlobalExportMappingStatus.DRAFT,
    )


class GlobalExportMappingStore(Protocol):
    """Keeps global export mappings by code."""

    def find(self, code: str) -> GlobalExportMapping | None: ...

    def save(self, item: GlobalExportMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExportMapping]: ...


@dataclass
class MemoryGlobalExportMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExportMapping]
    order: list[str]

    def find(self, code: str) -> GlobalExportMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExportMapping) -> None:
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

    def list(self) -> list[GlobalExportMapping]:
        out: list[GlobalExportMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_export_mapping_store() -> GlobalExportMappingStore:
    return MemoryGlobalExportMappingStore(items={}, order=[])


@dataclass
class CachedGlobalExportMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExportMappingStore
    entries: dict[str, GlobalExportMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExportMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExportMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExportMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExportMapping]:
        return self.inner.list()


def new_cached_global_export_mapping_store(
    inner: MemoryGlobalExportMappingStore,
    ttl: int,
    clock: Clock,
) -> GlobalExportMappingStore:
    return CachedGlobalExportMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExportMappingQuery:
    """Selects global export mappings. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExportMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExportMapping]) -> list[GlobalExportMapping]:
        matched: list[GlobalExportMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_export_mappings(
    store: GlobalExportMappingStore,
    query: GlobalExportMappingQuery,
) -> list[GlobalExportMapping]:
    return query.apply(store.list())


@dataclass
class GlobalExportMappingView:
    """How screens and exports show a global export mapping."""

    code: str
    label: str
    source_text: str
    pinned: str
    threshold: str
    priority: str
    owner_id_text: str
    freshness_hours: str
    sample_rate: str
    bytes_scanned: str
    status_label: str


def to_global_export_mapping_view(item: GlobalExportMapping) -> GlobalExportMappingView:
    return GlobalExportMappingView(
        code=item.code,
        label=truncate(item.label, 80),
        source_text=item.source,
        pinned=f"{item.pinned}",
        threshold=format(item.threshold, ".2f"),
        priority=str(item.priority),
        owner_id_text=truncate(item.owner_id, 80),
        freshness_hours=str(item.freshness_hours),
        sample_rate=format(item.sample_rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_global_export_mapping_views(items: list[GlobalExportMapping]) -> list[GlobalExportMappingView]:
    views: list[GlobalExportMappingView] = []
    for item in items:
        views.append(to_global_export_mapping_view(item))
    return views


def sum_global_export_mapping_view(view: GlobalExportMappingView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_priority = int(view.priority)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_threshold + float(parsed_priority) + float(parsed_freshness_hours)


@dataclass
class GlobalExportMappingReport:
    """Totals of global export mappings by source."""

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


def build_global_export_mapping_report(
    title: str,
    items: list[GlobalExportMapping],
    clock: Clock,
) -> GlobalExportMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return GlobalExportMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_global_export_mapping_code(code: str) -> str:
    """Puts a global export mapping code in its canonical GEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEM-"):
        return clean
    return f"GEM-{clean.replace(' ', '-')}"


def global_export_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_global_export_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-export-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_export_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90198.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90198.0:
            break
        spent += amount
        accepted += 1
    return accepted
