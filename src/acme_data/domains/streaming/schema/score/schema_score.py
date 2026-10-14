"""Schema scores: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class SchemaScoreStatus(StrEnum):
    """Where a schema score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaScore:
    """One schema score, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    updated_at: int
    timezone: str
    status: SchemaScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaScoreStatus) -> bool:
        match self.status:
            case SchemaScoreStatus.DRAFT:
                return next_ == SchemaScoreStatus.PENDING or next_ == SchemaScoreStatus.ACTIVE
            case SchemaScoreStatus.PENDING:
                return next_ == SchemaScoreStatus.SUSPENDED
            case SchemaScoreStatus.ACTIVE:
                return next_ == SchemaScoreStatus.SUSPENDED or next_ == SchemaScoreStatus.CLOSED
            case SchemaScoreStatus.SUSPENDED:
                match next_:
                    case SchemaScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SchemaScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> SchemaScore:
        return SchemaScore(
            code=self.code,
            title=self.title,
            region=self.region,
            updated_at=self.updated_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schema_score(code: str, title: str) -> SchemaScore:
    """Starts a schema score in status draft."""
    return SchemaScore(code=code, title=title, region="", updated_at=0, timezone="", status=SchemaScoreStatus.DRAFT)


class SchemaScoreStore(Protocol):
    """Keeps schema scores by code."""

    def find(self, code: str) -> SchemaScore | None: ...

    def save(self, item: SchemaScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaScore]: ...


@dataclass
class MemorySchemaScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaScore]
    order: list[str]

    def find(self, code: str) -> SchemaScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaScore) -> None:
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

    def list(self) -> list[SchemaScore]:
        out: list[SchemaScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_score_store() -> SchemaScoreStore:
    return MemorySchemaScoreStore(items={}, order=[])


@dataclass
class CachedSchemaScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaScoreStore
    entries: dict[str, SchemaScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaScore]:
        return self.inner.list()


def new_cached_schema_score_store(inner: MemorySchemaScoreStore, ttl: int, clock: Clock) -> SchemaScoreStore:
    return CachedSchemaScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaScoreQuery:
    """Selects schema scores. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaScore]) -> list[SchemaScore]:
        matched: list[SchemaScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_scores(store: SchemaScoreStore, query: SchemaScoreQuery) -> list[SchemaScore]:
    return query.apply(store.list())


class SchemaScoreAdjuster(Protocol):
    """One step of the schema score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaScore, value: float) -> float: ...


@dataclass
class FlaggedSchemaScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionSchemaScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SchemaScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSchemaScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaScoreEngine:
    """Runs the schema score steps in order and keeps a trace of each."""

    steps: list[SchemaScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SchemaScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SchemaScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schema_score_engine(flags: Registry) -> SchemaScoreEngine:
    return SchemaScoreEngine(
        steps=[FlaggedSchemaScoreAdjuster(flags=flags, flag="schema-score-regional", percent=-8.6), RegionSchemaScoreAdjuster(factors={"east": 0.91, "online": 1.32}), PercentSchemaScoreAdjuster(percent=12.6)],
        trace=[],
        floor=1.5,
        ceiling=42173.7,
    )


@dataclass
class SchemaScoreView:
    """How screens and exports show a schema score."""

    code: str
    title: str
    region: str
    updated_at: str
    timezone: str
    status_label: str


def to_schema_score_view(item: SchemaScore) -> SchemaScoreView:
    return SchemaScoreView(
        code=item.code,
        title=item.title,
        region=truncate(item.region, 80),
        updated_at=str(item.updated_at),
        timezone=truncate(item.timezone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_schema_score_views(items: list[SchemaScore]) -> list[SchemaScoreView]:
    views: list[SchemaScoreView] = []
    for item in items:
        views.append(to_schema_score_view(item))
    return views


def sum_schema_score_view(view: SchemaScoreView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


def classify_schema_score(score: float) -> str:
    """Names the band a schema score score falls in."""
    if score < 8.1:
        return "watch"
    if score < 11.6:
        return "elevated"
    return "high"


def normalize_schema_score_code(code: str) -> str:
    """Puts a schema score code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"


def merge_schema_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schema_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
