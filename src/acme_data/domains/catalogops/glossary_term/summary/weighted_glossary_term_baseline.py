"""Weighted glossary term baselines: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedGlossaryTermBaselineStatus(StrEnum):
    """Where a weighted glossary term baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedGlossaryTermBaseline:
    """A weighted glossary term baseline as the glossary term team keeps it."""

    code: str
    name: str
    quantity: int
    version: int
    floor_value: float
    watermark: int
    owner_id: str
    rate: float
    pinned: bool
    job_id: str
    status: WeightedGlossaryTermBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermBaselineStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermBaselineStatus.PROPOSED:
                return next_ == WeightedGlossaryTermBaselineStatus.REJECTED or next_ == WeightedGlossaryTermBaselineStatus.WITHDRAWN
            case WeightedGlossaryTermBaselineStatus.APPROVED:
                match next_:
                    case WeightedGlossaryTermBaselineStatus.WITHDRAWN:
                        return True
                return False
            case WeightedGlossaryTermBaselineStatus.REJECTED:
                match next_:
                    case WeightedGlossaryTermBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedGlossaryTermBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.version) * self.floor_value, 2)

    def copy(self) -> WeightedGlossaryTermBaseline:
        return WeightedGlossaryTermBaseline(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            version=self.version,
            floor_value=self.floor_value,
            watermark=self.watermark,
            owner_id=self.owner_id,
            rate=self.rate,
            pinned=self.pinned,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_glossary_term_baseline(code: str, name: str) -> WeightedGlossaryTermBaseline:
    """Starts a weighted glossary term baseline in status proposed."""
    return WeightedGlossaryTermBaseline(
        code=code,
        name=name,
        quantity=0,
        version=0,
        floor_value=0.0,
        watermark=0,
        owner_id="",
        rate=0.0,
        pinned=False,
        job_id="",
        status=WeightedGlossaryTermBaselineStatus.PROPOSED,
    )


class WeightedGlossaryTermBaselineStore(Protocol):
    """Keeps weighted glossary term baselines by code."""

    def find(self, code: str) -> WeightedGlossaryTermBaseline | None: ...

    def save(self, item: WeightedGlossaryTermBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGlossaryTermBaseline]: ...


@dataclass
class MemoryWeightedGlossaryTermBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGlossaryTermBaseline]
    order: list[str]

    def find(self, code: str) -> WeightedGlossaryTermBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGlossaryTermBaseline) -> None:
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

    def list(self) -> list[WeightedGlossaryTermBaseline]:
        out: list[WeightedGlossaryTermBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_glossary_term_baseline_store() -> WeightedGlossaryTermBaselineStore:
    return MemoryWeightedGlossaryTermBaselineStore(items={}, order=[])


@dataclass
class CachedWeightedGlossaryTermBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGlossaryTermBaselineStore
    entries: dict[str, WeightedGlossaryTermBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGlossaryTermBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGlossaryTermBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGlossaryTermBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGlossaryTermBaseline]:
        return self.inner.list()


def new_cached_weighted_glossary_term_baseline_store(
    inner: MemoryWeightedGlossaryTermBaselineStore,
    ttl: int,
    clock: Clock,
) -> WeightedGlossaryTermBaselineStore:
    return CachedWeightedGlossaryTermBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGlossaryTermBaselineQuery:
    """Selects weighted glossary term baselines. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGlossaryTermBaseline) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGlossaryTermBaseline]) -> list[WeightedGlossaryTermBaseline]:
        matched: list[WeightedGlossaryTermBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_glossary_term_baselines(
    store: WeightedGlossaryTermBaselineStore,
    query: WeightedGlossaryTermBaselineQuery,
) -> list[WeightedGlossaryTermBaseline]:
    return query.apply(store.list())


@dataclass
class WeightedGlossaryTermBaselineView:
    """How screens and exports show a weighted glossary term baseline."""

    code: str
    name: str
    quantity: str
    version: str
    floor_value: str
    watermark_text: str
    owner_id_text: str
    rate_text: str
    pinned: str
    job_id_text: str
    status_label: str


def to_weighted_glossary_term_baseline_view(item: WeightedGlossaryTermBaseline) -> WeightedGlossaryTermBaselineView:
    return WeightedGlossaryTermBaselineView(
        code=item.code,
        name=item.name,
        quantity=str(item.quantity),
        version=str(item.version),
        floor_value=format(item.floor_value, ".2f"),
        watermark_text=str(item.watermark),
        owner_id_text=item.owner_id,
        rate_text=format(item.rate, ".2f"),
        pinned=f"{item.pinned}",
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_glossary_term_baseline_views(
    items: list[WeightedGlossaryTermBaseline],
) -> list[WeightedGlossaryTermBaselineView]:
    views: list[WeightedGlossaryTermBaselineView] = []
    for item in items:
        views.append(to_weighted_glossary_term_baseline_view(item))
    return views


def sum_weighted_glossary_term_baseline_view(view: WeightedGlossaryTermBaselineView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_version = int(view.version)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_quantity) + float(parsed_version) + parsed_floor_value


@dataclass
class WeightedGlossaryTermBaselineReport:
    """Totals of weighted glossary term baselines by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_glossary_term_baseline_report(
    title: str,
    items: list[WeightedGlossaryTermBaseline],
    clock: Clock,
) -> WeightedGlossaryTermBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedGlossaryTermBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_glossary_term_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_weighted_glossary_term_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_glossary_term_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_glossary_term_baseline(score: float) -> str:
    """Names the band a weighted glossary term baseline score falls in."""
    if score < 9.7:
        return "high"
    if score < 36.8:
        return "ok"
    if score < 50.5:
        return "minimal"
    return "critical"
