"""Capped schema thresholds: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedSchemaThresholdStatus(StrEnum):
    """Where a capped schema threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedSchemaThreshold:
    """The record of a capped schema threshold and its current status."""

    code: str
    title: str
    category: str
    starts_at: int
    segment: str
    sample_rate: float
    ends_at: int
    owner_team: str
    currency: str
    version: int
    archived: bool
    status: CappedSchemaThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSchemaThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedSchemaThresholdStatus) -> bool:
        match self.status:
            case CappedSchemaThresholdStatus.NEW:
                match next_:
                    case CappedSchemaThresholdStatus.FAILED:
                        return True
                return False
            case CappedSchemaThresholdStatus.QUEUED:
                match next_:
                    case CappedSchemaThresholdStatus.RUNNING:
                        return True
                return False
            case CappedSchemaThresholdStatus.RUNNING:
                match next_:
                    case CappedSchemaThresholdStatus.DONE:
                        return True
                return False
            case CappedSchemaThresholdStatus.DONE:
                match next_:
                    case CappedSchemaThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSchemaThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schema threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.version) * float(self.starts_at), 2)

    def copy(self) -> CappedSchemaThreshold:
        return CappedSchemaThreshold(
            code=self.code,
            title=self.title,
            category=self.category,
            starts_at=self.starts_at,
            segment=self.segment,
            sample_rate=self.sample_rate,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            currency=self.currency,
            version=self.version,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_schema_threshold(code: str, title: str) -> CappedSchemaThreshold:
    """Starts a capped schema threshold in status new."""
    return CappedSchemaThreshold(
        code=code,
        title=title,
        category="",
        starts_at=0,
        segment="",
        sample_rate=0.0,
        ends_at=0,
        owner_team="",
        currency="",
        version=0,
        archived=False,
        status=CappedSchemaThresholdStatus.NEW,
    )


class CappedSchemaThresholdStore(Protocol):
    """Keeps capped schema thresholds by code."""

    def find(self, code: str) -> CappedSchemaThreshold | None: ...

    def save(self, item: CappedSchemaThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSchemaThreshold]: ...


@dataclass
class MemoryCappedSchemaThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSchemaThreshold]
    order: list[str]

    def find(self, code: str) -> CappedSchemaThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSchemaThreshold) -> None:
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

    def list(self) -> list[CappedSchemaThreshold]:
        out: list[CappedSchemaThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schema_threshold_store() -> CappedSchemaThresholdStore:
    return MemoryCappedSchemaThresholdStore(items={}, order=[])


@dataclass
class CachedCappedSchemaThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSchemaThresholdStore
    entries: dict[str, CappedSchemaThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSchemaThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSchemaThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSchemaThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSchemaThreshold]:
        return self.inner.list()


def new_cached_capped_schema_threshold_store(
    inner: MemoryCappedSchemaThresholdStore,
    ttl: int,
    clock: Clock,
) -> CappedSchemaThresholdStore:
    return CachedCappedSchemaThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSchemaThresholdQuery:
    """Selects capped schema thresholds. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSchemaThreshold) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSchemaThreshold]) -> list[CappedSchemaThreshold]:
        matched: list[CappedSchemaThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schema_thresholds(
    store: CappedSchemaThresholdStore,
    query: CappedSchemaThresholdQuery,
) -> list[CappedSchemaThreshold]:
    return query.apply(store.list())


class CappedSchemaThresholdModifier(Protocol):
    """One step of the capped schema threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float: ...


@dataclass
class CapCappedSchemaThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedSchemaThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedSchemaThresholdStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CategoryCappedSchemaThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedSchemaThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSchemaThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedSchemaThresholdEngine:
    """Runs the capped schema threshold steps in order and keeps a trace of each."""

    steps: list[CappedSchemaThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedSchemaThreshold) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[CappedSchemaThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_schema_threshold_engine() -> CappedSchemaThresholdEngine:
    return CappedSchemaThresholdEngine(
        steps=[CapCappedSchemaThresholdAdjuster(cap=8206.0), MinimumCappedSchemaThresholdAdjuster(minimum=22.7), CappedSchemaThresholdStartsAtOffsetAdjuster(weight=0.96), CategoryCappedSchemaThresholdAdjuster(factors={"retail": 0.86, "south": 0.85}), PercentCappedSchemaThresholdAdjuster(percent=-5.1)],
        trace=[],
        floor=4.7,
        ceiling=4100.4,
    )


@dataclass
class CappedSchemaThresholdView:
    """How screens and exports show a capped schema threshold."""

    code: str
    title: str
    category: str
    starts_at_text: str
    segment: str
    sample_rate_text: str
    ends_at_text: str
    owner_team: str
    currency: str
    version_text: str
    archived: str
    status_label: str


def to_capped_schema_threshold_view(item: CappedSchemaThreshold) -> CappedSchemaThresholdView:
    return CappedSchemaThresholdView(
        code=item.code,
        title=item.title,
        category=item.category,
        starts_at_text=str(item.starts_at),
        segment=truncate(item.segment, 64),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ends_at_text=str(item.ends_at),
        owner_team=truncate(item.owner_team, 80),
        currency=item.currency,
        version_text=str(item.version),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_schema_threshold_views(items: list[CappedSchemaThreshold]) -> list[CappedSchemaThresholdView]:
    views: list[CappedSchemaThresholdView] = []
    for item in items:
        views.append(to_capped_schema_threshold_view(item))
    return views


def sum_capped_schema_threshold_view(view: CappedSchemaThresholdView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_starts_at) + parsed_sample_rate + float(parsed_ends_at)


def probe_capped_schema_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-schema-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_schema_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_schema_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
