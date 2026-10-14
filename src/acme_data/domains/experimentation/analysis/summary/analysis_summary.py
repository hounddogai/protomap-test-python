"""Analysis summaries: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class AnalysisSummaryStatus(StrEnum):
    """Where a analysis summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AnalysisSummary:
    """The record of a analysis summary and its current status."""

    code: str
    label: str
    region: str
    margin: float
    drift: float
    freshness_hours: int
    amount: float
    summary: str
    sequence: int
    source: str
    status: AnalysisSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AnalysisSummaryStatus) -> bool:
        match self.status:
            case AnalysisSummaryStatus.PROPOSED:
                return next_ == AnalysisSummaryStatus.APPROVED
            case AnalysisSummaryStatus.APPROVED:
                return next_ == AnalysisSummaryStatus.WITHDRAWN
            case AnalysisSummaryStatus.REJECTED:
                match next_:
                    case AnalysisSummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.margin + self.amount, 2)

    def copy(self) -> AnalysisSummary:
        return AnalysisSummary(
            code=self.code,
            label=self.label,
            region=self.region,
            margin=self.margin,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            summary=self.summary,
            sequence=self.sequence,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_analysis_summary(code: str, label: str) -> AnalysisSummary:
    """Starts a analysis summary in status proposed."""
    return AnalysisSummary(
        code=code,
        label=label,
        region="",
        margin=0.0,
        drift=0.0,
        freshness_hours=0,
        amount=0.0,
        summary="",
        sequence=0,
        source="",
        status=AnalysisSummaryStatus.PROPOSED,
    )


class AnalysisSummaryStore(Protocol):
    """Keeps analysis summaries by code."""

    def find(self, code: str) -> AnalysisSummary | None: ...

    def save(self, item: AnalysisSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisSummary]: ...


@dataclass
class MemoryAnalysisSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisSummary]
    order: list[str]

    def find(self, code: str) -> AnalysisSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisSummary) -> None:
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

    def list(self) -> list[AnalysisSummary]:
        out: list[AnalysisSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_summary_store() -> AnalysisSummaryStore:
    return MemoryAnalysisSummaryStore(items={}, order=[])


@dataclass
class CachedAnalysisSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisSummaryStore
    entries: dict[str, AnalysisSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisSummary]:
        return self.inner.list()


def new_cached_analysis_summary_store(
    inner: MemoryAnalysisSummaryStore,
    ttl: int,
    clock: Clock,
) -> AnalysisSummaryStore:
    return CachedAnalysisSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisSummaryQuery:
    """Selects analysis summaries. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisSummary]) -> list[AnalysisSummary]:
        matched: list[AnalysisSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_summaries(store: AnalysisSummaryStore, query: AnalysisSummaryQuery) -> list[AnalysisSummary]:
    return query.apply(store.list())


class AnalysisSummaryModifier(Protocol):
    """One step of the analysis summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisSummary, value: float) -> float: ...


@dataclass
class TieredAnalysisSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAnalysisSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAnalysisSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAnalysisSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AnalysisSummaryAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: AnalysisSummary, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class AnalysisSummaryEngine:
    """Runs the analysis summary steps in order and keeps a trace of each."""

    steps: list[AnalysisSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisSummary) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_summary_engine() -> AnalysisSummaryEngine:
    return AnalysisSummaryEngine(
        steps=[TieredAnalysisSummaryAdjuster(bounds=[928.0, 2526.0, 7827.0, 8975.0], rates=[1.17, 0.97, 0.89, 0.99]), MinimumAnalysisSummaryAdjuster(minimum=30.5), PercentAnalysisSummaryAdjuster(percent=-22.7), RoundingAnalysisSummaryAdjuster(step=1.0), AnalysisSummaryAmountOffsetAdjuster(weight=1.33)],
        trace=[],
        floor=4.8,
        ceiling=75593.1,
    )


def analysis_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58602.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58602.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_analysis_summary(score: float) -> str:
    """Names the band a analysis summary score falls in."""
    if score < 18.9:
        return "elevated"
    if score < 47.9:
        return "ok"
    if score < 70.8:
        return "medium"
    return "minimal"
