"""Tiered view plans: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class TieredViewPlanStatus(StrEnum):
    """Where a tiered view plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredViewPlan:
    """A tiered view plan as the view team keeps it."""

    code: str
    title: str
    source: str
    ratio: float
    batch_size: int
    partition: str
    tags: list[str]
    status: TieredViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredViewPlanStatus) -> bool:
        match self.status:
            case TieredViewPlanStatus.OPEN:
                match next_:
                    case TieredViewPlanStatus.REOPENED | TieredViewPlanStatus.ARCHIVED:
                        return True
                return False
            case TieredViewPlanStatus.IN_REVIEW:
                match next_:
                    case TieredViewPlanStatus.ARCHIVED:
                        return True
                return False
            case TieredViewPlanStatus.RESOLVED:
                match next_:
                    case TieredViewPlanStatus.REOPENED:
                        return True
                return False
            case TieredViewPlanStatus.REOPENED:
                match next_:
                    case TieredViewPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.batch_size) - self.ratio, 2)

    def copy(self) -> TieredViewPlan:
        return TieredViewPlan(
            code=self.code,
            title=self.title,
            source=self.source,
            ratio=self.ratio,
            batch_size=self.batch_size,
            partition=self.partition,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_view_plan(code: str, title: str) -> TieredViewPlan:
    """Starts a tiered view plan in status open."""
    return TieredViewPlan(
        code=code,
        title=title,
        source="",
        ratio=0.0,
        batch_size=0,
        partition="",
        tags=[],
        status=TieredViewPlanStatus.OPEN,
    )


class TieredViewPlanStore(Protocol):
    """Keeps tiered view plans by code."""

    def find(self, code: str) -> TieredViewPlan | None: ...

    def save(self, item: TieredViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredViewPlan]: ...


@dataclass
class MemoryTieredViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredViewPlan]
    order: list[str]

    def find(self, code: str) -> TieredViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredViewPlan) -> None:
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

    def list(self) -> list[TieredViewPlan]:
        out: list[TieredViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_view_plan_store() -> TieredViewPlanStore:
    return MemoryTieredViewPlanStore(items={}, order=[])


@dataclass
class CachedTieredViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredViewPlanStore
    entries: dict[str, TieredViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredViewPlan]:
        return self.inner.list()


def new_cached_tiered_view_plan_store(
    inner: MemoryTieredViewPlanStore,
    ttl: int,
    clock: Clock,
) -> TieredViewPlanStore:
    return CachedTieredViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredViewPlanQuery:
    """Selects tiered view plans. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredViewPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredViewPlan]) -> list[TieredViewPlan]:
        matched: list[TieredViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_view_plans(store: TieredViewPlanStore, query: TieredViewPlanQuery) -> list[TieredViewPlan]:
    return query.apply(store.list())


class TieredViewPlanFactor(Protocol):
    """One step of the tiered view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredViewPlan, value: float) -> float: ...


@dataclass
class TieredTieredViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceTieredViewPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredViewPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredViewPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredViewPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredViewPlanEngine:
    """Runs the tiered view plan steps in order and keeps a trace of each."""

    steps: list[TieredViewPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredViewPlan) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_view_plan_engine() -> TieredViewPlanEngine:
    return TieredViewPlanEngine(
        steps=[TieredTieredViewPlanAdjuster(bounds=[6791.0, 8744.0], rates=[0.92, 0.8]), SourceTieredViewPlanAdjuster(factors={"west": 0.96, "east": 1.11, "retail": 1.17}), MinimumTieredViewPlanAdjuster(minimum=33.9)],
        trace=[],
        floor=1.6,
        ceiling=22662.0,
    )


def tiered_view_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_tiered_view_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
