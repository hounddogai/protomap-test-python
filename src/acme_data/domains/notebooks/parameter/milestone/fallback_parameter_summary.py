"""Fallback parameter summaries: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.item.snapshot_item import SnapshotItem, normalize_snapshot_item_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackParameterSummaryStatus(StrEnum):
    """Where a fallback parameter summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackParameterSummary:
    """A fallback parameter summary. Its code is unique within a tenant."""

    code: str
    title: str
    external_ref: str
    budget: float
    window_days: int
    margin: float
    status: FallbackParameterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackParameterSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackParameterSummaryStatus) -> bool:
        match self.status:
            case FallbackParameterSummaryStatus.DRAFT:
                return next_ == FallbackParameterSummaryStatus.CLOSED
            case FallbackParameterSummaryStatus.PENDING:
                return next_ == FallbackParameterSummaryStatus.CLOSED
            case FallbackParameterSummaryStatus.ACTIVE:
                return next_ == FallbackParameterSummaryStatus.SUSPENDED or next_ == FallbackParameterSummaryStatus.CLOSED
            case FallbackParameterSummaryStatus.SUSPENDED:
                match next_:
                    case FallbackParameterSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackParameterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback parameter summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(self.budget * self.margin, 2)

    def copy(self) -> FallbackParameterSummary:
        return FallbackParameterSummary(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            budget=self.budget,
            window_days=self.window_days,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_parameter_summary(code: str, title: str) -> FallbackParameterSummary:
    """Starts a fallback parameter summary in status draft."""
    return FallbackParameterSummary(
        code=code,
        title=title,
        external_ref="",
        budget=0.0,
        window_days=0,
        margin=0.0,
        status=FallbackParameterSummaryStatus.DRAFT,
    )


class FallbackParameterSummaryStore(Protocol):
    """Keeps fallback parameter summaries by code."""

    def find(self, code: str) -> FallbackParameterSummary | None: ...

    def save(self, item: FallbackParameterSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackParameterSummary]: ...


@dataclass
class MemoryFallbackParameterSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackParameterSummary]
    order: list[str]

    def find(self, code: str) -> FallbackParameterSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackParameterSummary) -> None:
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

    def list(self) -> list[FallbackParameterSummary]:
        out: list[FallbackParameterSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_parameter_summary_store() -> FallbackParameterSummaryStore:
    return MemoryFallbackParameterSummaryStore(items={}, order=[])


@dataclass
class CachedFallbackParameterSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackParameterSummaryStore
    entries: dict[str, FallbackParameterSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackParameterSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackParameterSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackParameterSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackParameterSummary]:
        return self.inner.list()


def new_cached_fallback_parameter_summary_store(
    inner: MemoryFallbackParameterSummaryStore,
    ttl: int,
    clock: Clock,
) -> FallbackParameterSummaryStore:
    return CachedFallbackParameterSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackParameterSummaryQuery:
    """Selects fallback parameter summaries. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackParameterSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackParameterSummary]) -> list[FallbackParameterSummary]:
        matched: list[FallbackParameterSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_parameter_summaries(
    store: FallbackParameterSummaryStore,
    query: FallbackParameterSummaryQuery,
) -> list[FallbackParameterSummary]:
    return query.apply(store.list())


class FallbackParameterSummaryAdjuster(Protocol):
    """One step of the fallback parameter summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackParameterSummary, value: float) -> float: ...


@dataclass
class FallbackParameterSummaryBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: FallbackParameterSummary, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingFallbackParameterSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackParameterSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackParameterSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackParameterSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackParameterSummaryEngine:
    """Runs the fallback parameter summary steps in order and keeps a trace of each."""

    steps: list[FallbackParameterSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackParameterSummary) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[FallbackParameterSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_parameter_summary_engine() -> FallbackParameterSummaryEngine:
    return FallbackParameterSummaryEngine(
        steps=[FallbackParameterSummaryBudgetOffsetAdjuster(weight=0.63), RoundingFallbackParameterSummaryAdjuster(step=1.0), PercentFallbackParameterSummaryAdjuster(percent=13.4)],
        trace=[],
        floor=4.3,
        ceiling=86410.9,
    )


def fallback_parameter_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31316.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31316.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_parameter_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_fallback_parameter_summary_code(code: str) -> str:
    """Puts a fallback parameter summary code in its canonical FPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FPS-"):
        return clean
    return f"FPS-{clean.replace(' ', '-')}"


def fallback_parameter_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_snapshot_items_for_summary(items: list[SnapshotItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_parameter_summaries_from_item(items: list[SnapshotItem]) -> list[FallbackParameterSummary]:
    out: list[FallbackParameterSummary] = []
    for item in items:
        derived = new_fallback_parameter_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_fallback_parameter_summary(item: FallbackParameterSummary) -> str:
    return normalize_snapshot_item_code(item.code)
