"""Weighted domain summaries: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.exception.capped_domain_claim import capped_domain_claim_bucket
from acme_data.domains.catalogops.domain.exception.weighted_domain_adjustment import WeightedDomainAdjustment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class WeightedDomainSummaryStatus(StrEnum):
    """Where a weighted domain summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedDomainSummary:
    """A weighted domain summary. Its code is unique within a tenant."""

    code: str
    title: str
    revision: int
    dataset_id: str
    freshness_hours: int
    currency: str
    segment: str
    column: str
    watermark: int
    grace_days: int
    status: WeightedDomainSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDomainSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedDomainSummaryStatus) -> bool:
        match self.status:
            case WeightedDomainSummaryStatus.OPEN:
                match next_:
                    case WeightedDomainSummaryStatus.IN_REVIEW | WeightedDomainSummaryStatus.ARCHIVED:
                        return True
                return False
            case WeightedDomainSummaryStatus.IN_REVIEW:
                return next_ == WeightedDomainSummaryStatus.REOPENED
            case WeightedDomainSummaryStatus.RESOLVED:
                return next_ == WeightedDomainSummaryStatus.REOPENED or next_ == WeightedDomainSummaryStatus.ARCHIVED
            case WeightedDomainSummaryStatus.REOPENED:
                match next_:
                    case WeightedDomainSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDomainSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted domain summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'weighted domain summary'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.grace_days), 2)

    def copy(self) -> WeightedDomainSummary:
        return WeightedDomainSummary(
            code=self.code,
            title=self.title,
            revision=self.revision,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            currency=self.currency,
            segment=self.segment,
            column=self.column,
            watermark=self.watermark,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_domain_summary(code: str, title: str) -> WeightedDomainSummary:
    """Starts a weighted domain summary in status open."""
    return WeightedDomainSummary(
        code=code,
        title=title,
        revision=0,
        dataset_id="",
        freshness_hours=0,
        currency="",
        segment="",
        column="",
        watermark=0,
        grace_days=0,
        status=WeightedDomainSummaryStatus.OPEN,
    )


class WeightedDomainSummaryStore(Protocol):
    """Keeps weighted domain summaries by code."""

    def find(self, code: str) -> WeightedDomainSummary | None: ...

    def save(self, item: WeightedDomainSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDomainSummary]: ...


@dataclass
class MemoryWeightedDomainSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDomainSummary]
    order: list[str]

    def find(self, code: str) -> WeightedDomainSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDomainSummary) -> None:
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

    def list(self) -> list[WeightedDomainSummary]:
        out: list[WeightedDomainSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_domain_summary_store() -> WeightedDomainSummaryStore:
    return MemoryWeightedDomainSummaryStore(items={}, order=[])


@dataclass
class CachedWeightedDomainSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDomainSummaryStore
    entries: dict[str, WeightedDomainSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDomainSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDomainSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDomainSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDomainSummary]:
        return self.inner.list()


def new_cached_weighted_domain_summary_store(
    inner: MemoryWeightedDomainSummaryStore,
    ttl: int,
    clock: Clock,
) -> WeightedDomainSummaryStore:
    return CachedWeightedDomainSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDomainSummaryQuery:
    """Selects weighted domain summaries. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDomainSummary) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDomainSummary]) -> list[WeightedDomainSummary]:
        matched: list[WeightedDomainSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_domain_summaries(
    store: WeightedDomainSummaryStore,
    query: WeightedDomainSummaryQuery,
) -> list[WeightedDomainSummary]:
    return query.apply(store.list())


class WeightedDomainSummaryFactor(Protocol):
    """One step of the weighted domain summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDomainSummary, value: float) -> float: ...


@dataclass
class MinimumWeightedDomainSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDomainSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedDomainSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDomainSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapWeightedDomainSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedDomainSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedDomainSummaryEngine:
    """Runs the weighted domain summary steps in order and keeps a trace of each."""

    steps: list[WeightedDomainSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedDomainSummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedDomainSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_domain_summary_engine() -> WeightedDomainSummaryEngine:
    return WeightedDomainSummaryEngine(
        steps=[MinimumWeightedDomainSummaryAdjuster(minimum=5.4), TieredWeightedDomainSummaryAdjuster(bounds=[3041.0, 4093.0], rates=[1.07, 1.08]), CapWeightedDomainSummaryAdjuster(cap=6257.0)],
        trace=[],
        floor=4.3,
        ceiling=19090.1,
    )


def weighted_domain_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73241.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73241.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_domain_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_weighted_domain_adjustments_for_summary(items: list[WeightedDomainAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_domain_summaries_from_adjustment(
    items: list[WeightedDomainAdjustment],
) -> list[WeightedDomainSummary]:
    out: list[WeightedDomainSummary] = []
    for item in items:
        derived = new_weighted_domain_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_weighted_domain_summary(item: WeightedDomainSummary) -> str:
    return capped_domain_claim_bucket(item.adjusted_load())
