"""Schema bundles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchemaBundleStatus(StrEnum):
    """Where a schema bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SchemaBundle:
    """A schema bundle. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    watermark: int
    row_count: int
    status: SchemaBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SchemaBundleStatus) -> bool:
        match self.status:
            case SchemaBundleStatus.PLANNED:
                match next_:
                    case SchemaBundleStatus.COMPLETED | SchemaBundleStatus.CANCELLED:
                        return True
                return False
            case SchemaBundleStatus.SCHEDULED:
                return next_ == SchemaBundleStatus.COMPLETED
            case SchemaBundleStatus.IN_PROGRESS:
                return next_ == SchemaBundleStatus.COMPLETED or next_ == SchemaBundleStatus.CANCELLED
            case SchemaBundleStatus.COMPLETED:
                match next_:
                    case SchemaBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.watermark) + float(self.row_count), 2)

    def copy(self) -> SchemaBundle:
        return SchemaBundle(
            code=self.code,
            title=self.title,
            limit=self.limit,
            watermark=self.watermark,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schema_bundle(code: str, title: str) -> SchemaBundle:
    """Starts a schema bundle in status planned."""
    return SchemaBundle(
        code=code,
        title=title,
        limit=0,
        watermark=0,
        row_count=0,
        status=SchemaBundleStatus.PLANNED,
    )


class SchemaBundleStore(Protocol):
    """Keeps schema bundles by code."""

    def find(self, code: str) -> SchemaBundle | None: ...

    def save(self, item: SchemaBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaBundle]: ...


@dataclass
class MemorySchemaBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaBundle]
    order: list[str]

    def find(self, code: str) -> SchemaBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaBundle) -> None:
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

    def list(self) -> list[SchemaBundle]:
        out: list[SchemaBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_bundle_store() -> SchemaBundleStore:
    return MemorySchemaBundleStore(items={}, order=[])


@dataclass
class CachedSchemaBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaBundleStore
    entries: dict[str, SchemaBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaBundle]:
        return self.inner.list()


def new_cached_schema_bundle_store(inner: MemorySchemaBundleStore, ttl: int, clock: Clock) -> SchemaBundleStore:
    return CachedSchemaBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaBundleQuery:
    """Selects schema bundles. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaBundle]) -> list[SchemaBundle]:
        matched: list[SchemaBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_bundles(store: SchemaBundleStore, query: SchemaBundleQuery) -> list[SchemaBundle]:
    return query.apply(store.list())


class SchemaBundleAdjuster(Protocol):
    """One step of the schema bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaBundle, value: float) -> float: ...


@dataclass
class MinimumSchemaBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSchemaBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleSchemaBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SchemaBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaBundleEngine:
    """Runs the schema bundle steps in order and keeps a trace of each."""

    steps: list[SchemaBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaBundle) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[SchemaBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_bundle_engine() -> SchemaBundleEngine:
    return SchemaBundleEngine(
        steps=[MinimumSchemaBundleAdjuster(minimum=10.3), PercentSchemaBundleAdjuster(percent=11.0), TieredSchemaBundleAdjuster(bounds=[6560.0, 7383.0, 8198.0], rates=[0.89, 1.14, 0.83]), TitleSchemaBundleAdjuster(factors={"online": 0.99, "west": 1.03})],
        trace=[],
        floor=4.8,
        ceiling=6754.4,
    )


@dataclass
class SchemaBundleView:
    """How screens and exports show a schema bundle."""

    code: str
    title: str
    limit: str
    watermark: str
    row_count_text: str
    status_label: str


def to_schema_bundle_view(item: SchemaBundle) -> SchemaBundleView:
    return SchemaBundleView(
        code=item.code,
        title=item.title,
        limit=str(item.limit),
        watermark=str(item.watermark),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_schema_bundle_views(items: list[SchemaBundle]) -> list[SchemaBundleView]:
    views: list[SchemaBundleView] = []
    for item in items:
        views.append(to_schema_bundle_view(item))
    return views


def sum_schema_bundle_view(view: SchemaBundleView) -> float:
    parsed_limit = int(view.limit)
    parsed_watermark = int(view.watermark)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_limit) + float(parsed_watermark) + float(parsed_row_count)


def probe_schema_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schema_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schema_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def schema_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
