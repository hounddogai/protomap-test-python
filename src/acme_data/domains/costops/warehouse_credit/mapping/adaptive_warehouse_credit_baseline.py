"""Adaptive warehouse credit baselines: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class AdaptiveWarehouseCreditBaselineStatus(StrEnum):
    """Where a adaptive warehouse credit baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveWarehouseCreditBaseline:
    """A adaptive warehouse credit baseline as the warehouse credit team keeps it."""

    code: str
    name: str
    column: str
    attributes: dict[str, str]
    dataset_id: str
    source: str
    score: float
    status: AdaptiveWarehouseCreditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveWarehouseCreditBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveWarehouseCreditBaselineStatus) -> bool:
        match self.status:
            case AdaptiveWarehouseCreditBaselineStatus.IDLE:
                match next_:
                    case AdaptiveWarehouseCreditBaselineStatus.WARMING | AdaptiveWarehouseCreditBaselineStatus.READY:
                        return True
                return False
            case AdaptiveWarehouseCreditBaselineStatus.WARMING:
                match next_:
                    case AdaptiveWarehouseCreditBaselineStatus.READY:
                        return True
                return False
            case AdaptiveWarehouseCreditBaselineStatus.READY:
                return next_ == AdaptiveWarehouseCreditBaselineStatus.DRAINING or next_ == AdaptiveWarehouseCreditBaselineStatus.STOPPED
            case AdaptiveWarehouseCreditBaselineStatus.DRAINING:
                return next_ == AdaptiveWarehouseCreditBaselineStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveWarehouseCreditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive warehouse credit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AdaptiveWarehouseCreditBaseline:
        return AdaptiveWarehouseCreditBaseline(
            code=self.code,
            name=self.name,
            column=self.column,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            source=self.source,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_warehouse_credit_baseline(code: str, name: str) -> AdaptiveWarehouseCreditBaseline:
    """Starts a adaptive warehouse credit baseline in status idle."""
    return AdaptiveWarehouseCreditBaseline(
        code=code,
        name=name,
        column="",
        attributes={},
        dataset_id="",
        source="",
        score=0.0,
        status=AdaptiveWarehouseCreditBaselineStatus.IDLE,
    )


class AdaptiveWarehouseCreditBaselineStore(Protocol):
    """Keeps adaptive warehouse credit baselines by code."""

    def find(self, code: str) -> AdaptiveWarehouseCreditBaseline | None: ...

    def save(self, item: AdaptiveWarehouseCreditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveWarehouseCreditBaseline]: ...


@dataclass
class MemoryAdaptiveWarehouseCreditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveWarehouseCreditBaseline]
    order: list[str]

    def find(self, code: str) -> AdaptiveWarehouseCreditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveWarehouseCreditBaseline) -> None:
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

    def list(self) -> list[AdaptiveWarehouseCreditBaseline]:
        out: list[AdaptiveWarehouseCreditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_warehouse_credit_baseline_store() -> AdaptiveWarehouseCreditBaselineStore:
    return MemoryAdaptiveWarehouseCreditBaselineStore(items={}, order=[])


@dataclass
class CachedAdaptiveWarehouseCreditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveWarehouseCreditBaselineStore
    entries: dict[str, AdaptiveWarehouseCreditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveWarehouseCreditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveWarehouseCreditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveWarehouseCreditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveWarehouseCreditBaseline]:
        return self.inner.list()


def new_cached_adaptive_warehouse_credit_baseline_store(
    inner: MemoryAdaptiveWarehouseCreditBaselineStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveWarehouseCreditBaselineStore:
    return CachedAdaptiveWarehouseCreditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveWarehouseCreditBaselineQuery:
    """Selects adaptive warehouse credit baselines. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveWarehouseCreditBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveWarehouseCreditBaseline]) -> list[AdaptiveWarehouseCreditBaseline]:
        matched: list[AdaptiveWarehouseCreditBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_warehouse_credit_baselines(
    store: AdaptiveWarehouseCreditBaselineStore,
    query: AdaptiveWarehouseCreditBaselineQuery,
) -> list[AdaptiveWarehouseCreditBaseline]:
    return query.apply(store.list())


class AdaptiveWarehouseCreditBaselineModifier(Protocol):
    """One step of the adaptive warehouse credit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveWarehouseCreditBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveWarehouseCreditBaselineScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SourceAdaptiveWarehouseCreditBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveWarehouseCreditBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveWarehouseCreditBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveWarehouseCreditBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveWarehouseCreditBaselineEngine:
    """Runs the adaptive warehouse credit baseline steps in order and keeps a trace of each."""

    steps: list[AdaptiveWarehouseCreditBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveWarehouseCreditBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveWarehouseCreditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_warehouse_credit_baseline_engine(flags: Registry) -> AdaptiveWarehouseCreditBaselineEngine:
    return AdaptiveWarehouseCreditBaselineEngine(
        steps=[FlaggedAdaptiveWarehouseCreditBaselineAdjuster(flags=flags, flag="adaptive-warehouse-credit-baseline-strict", percent=9.1), AdaptiveWarehouseCreditBaselineScoreOffsetAdjuster(weight=0.52), SourceAdaptiveWarehouseCreditBaselineAdjuster(factors={"north": 0.96}), CapAdaptiveWarehouseCreditBaselineAdjuster(cap=18532.0), RoundingAdaptiveWarehouseCreditBaselineAdjuster(step=1.0)],
        trace=[],
        floor=0.6,
        ceiling=52333.5,
    )


@dataclass
class AdaptiveWarehouseCreditBaselineView:
    """How screens and exports show a adaptive warehouse credit baseline."""

    code: str
    name: str
    column_text: str
    dataset_id: str
    source: str
    score: str
    status_label: str


def to_adaptive_warehouse_credit_baseline_view(
    item: AdaptiveWarehouseCreditBaseline,
) -> AdaptiveWarehouseCreditBaselineView:
    return AdaptiveWarehouseCreditBaselineView(
        code=item.code,
        name=item.name,
        column_text=item.column,
        dataset_id=item.dataset_id,
        source=item.source,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_warehouse_credit_baseline_views(
    items: list[AdaptiveWarehouseCreditBaseline],
) -> list[AdaptiveWarehouseCreditBaselineView]:
    views: list[AdaptiveWarehouseCreditBaselineView] = []
    for item in items:
        views.append(to_adaptive_warehouse_credit_baseline_view(item))
    return views


def sum_adaptive_warehouse_credit_baseline_view(view: AdaptiveWarehouseCreditBaselineView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def merge_adaptive_warehouse_credit_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_warehouse_credit_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
