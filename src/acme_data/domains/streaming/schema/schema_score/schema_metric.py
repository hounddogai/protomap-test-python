"""Schema metrics: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaMetricStatus(StrEnum):
    """Where a schema metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SchemaMetric:
    """A schema metric. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    channel: str
    checksum: str
    score: float
    status: SchemaMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SchemaMetricStatus) -> bool:
        match self.status:
            case SchemaMetricStatus.CREATED:
                return next_ == SchemaMetricStatus.VALIDATED
            case SchemaMetricStatus.VALIDATED:
                return next_ == SchemaMetricStatus.RETIRED
            case SchemaMetricStatus.PUBLISHED:
                return next_ == SchemaMetricStatus.RETIRED
        return False

    def move_to(self, next_: SchemaMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> SchemaMetric:
        return SchemaMetric(
            code=self.code,
            name=self.name,
            partition=self.partition,
            channel=self.channel,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schema_metric(code: str, name: str) -> SchemaMetric:
    """Starts a schema metric in status created."""
    return SchemaMetric(
        code=code,
        name=name,
        partition="",
        channel="",
        checksum="",
        score=0.0,
        status=SchemaMetricStatus.CREATED,
    )


class SchemaMetricStore(Protocol):
    """Keeps schema metrics by code."""

    def find(self, code: str) -> SchemaMetric | None: ...

    def save(self, item: SchemaMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaMetric]: ...


@dataclass
class MemorySchemaMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaMetric]
    order: list[str]

    def find(self, code: str) -> SchemaMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaMetric) -> None:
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

    def list(self) -> list[SchemaMetric]:
        out: list[SchemaMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_metric_store() -> SchemaMetricStore:
    return MemorySchemaMetricStore(items={}, order=[])


@dataclass
class CachedSchemaMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaMetricStore
    entries: dict[str, SchemaMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaMetric]:
        return self.inner.list()


def new_cached_schema_metric_store(inner: MemorySchemaMetricStore, ttl: int, clock: Clock) -> SchemaMetricStore:
    return CachedSchemaMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaMetricQuery:
    """Selects schema metrics. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaMetric]) -> list[SchemaMetric]:
        matched: list[SchemaMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_metrics(store: SchemaMetricStore, query: SchemaMetricQuery) -> list[SchemaMetric]:
    return query.apply(store.list())


@dataclass
class SchemaMetricView:
    """How screens and exports show a schema metric."""

    code: str
    name: str
    partition: str
    channel: str
    checksum_text: str
    score: str
    status_label: str


def to_schema_metric_view(item: SchemaMetric) -> SchemaMetricView:
    return SchemaMetricView(
        code=item.code,
        name=item.name,
        partition=item.partition,
        channel=truncate(item.channel, 64),
        checksum_text=item.checksum,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schema_metric_views(items: list[SchemaMetric]) -> list[SchemaMetricView]:
    views: list[SchemaMetricView] = []
    for item in items:
        views.append(to_schema_metric_view(item))
    return views


def sum_schema_metric_view(view: SchemaMetricView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class SchemaMetricReport:
    """Totals of schema metrics by channel."""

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


def build_schema_metric_report(title: str, items: list[SchemaMetric], clock: Clock) -> SchemaMetricReport:
    groups: dict[str, list[SchemaMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SchemaMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_schema_metric(score: float) -> str:
    """Names the band a schema metric score falls in."""
    if score < 20.3:
        return "elevated"
    if score < 43.8:
        return "medium"
    if score < 77.5:
        return "ok"
    if score < 77.9:
        return "high"
    return "critical"


def normalize_schema_metric_code(code: str) -> str:
    """Puts a schema metric code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"
