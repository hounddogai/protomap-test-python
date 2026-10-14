"""Pending analysis estimates: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_batch.legacy_guardrail_group import (
    LegacyGuardrailGroup,
    legacy_guardrail_group_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAnalysisEstimateStatus(StrEnum):
    """Where a pending analysis estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingAnalysisEstimate:
    """A pending analysis estimate. Its code is unique within a tenant."""

    code: str
    title: str
    feature_name: str
    ceiling: float
    channel: str
    source: str
    approved: bool
    locale: str
    status: PendingAnalysisEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisEstimateStatus) -> bool:
        match self.status:
            case PendingAnalysisEstimateStatus.OPEN:
                return next_ == PendingAnalysisEstimateStatus.REOPENED
            case PendingAnalysisEstimateStatus.IN_REVIEW:
                return next_ == PendingAnalysisEstimateStatus.RESOLVED or next_ == PendingAnalysisEstimateStatus.ARCHIVED
            case PendingAnalysisEstimateStatus.RESOLVED:
                return next_ == PendingAnalysisEstimateStatus.REOPENED or next_ == PendingAnalysisEstimateStatus.ARCHIVED
            case PendingAnalysisEstimateStatus.REOPENED:
                return next_ == PendingAnalysisEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingAnalysisEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> PendingAnalysisEstimate:
        return PendingAnalysisEstimate(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            ceiling=self.ceiling,
            channel=self.channel,
            source=self.source,
            approved=self.approved,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_analysis_estimate(code: str, title: str) -> PendingAnalysisEstimate:
    """Starts a pending analysis estimate in status open."""
    return PendingAnalysisEstimate(
        code=code,
        title=title,
        feature_name="",
        ceiling=0.0,
        channel="",
        source="",
        approved=False,
        locale="",
        status=PendingAnalysisEstimateStatus.OPEN,
    )


class PendingAnalysisEstimateStore(Protocol):
    """Keeps pending analysis estimates by code."""

    def find(self, code: str) -> PendingAnalysisEstimate | None: ...

    def save(self, item: PendingAnalysisEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAnalysisEstimate]: ...


@dataclass
class MemoryPendingAnalysisEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAnalysisEstimate]
    order: list[str]

    def find(self, code: str) -> PendingAnalysisEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAnalysisEstimate) -> None:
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

    def list(self) -> list[PendingAnalysisEstimate]:
        out: list[PendingAnalysisEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_analysis_estimate_store() -> PendingAnalysisEstimateStore:
    return MemoryPendingAnalysisEstimateStore(items={}, order=[])


@dataclass
class CachedPendingAnalysisEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAnalysisEstimateStore
    entries: dict[str, PendingAnalysisEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAnalysisEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAnalysisEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAnalysisEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAnalysisEstimate]:
        return self.inner.list()


def new_cached_pending_analysis_estimate_store(
    inner: MemoryPendingAnalysisEstimateStore,
    ttl: int,
    clock: Clock,
) -> PendingAnalysisEstimateStore:
    return CachedPendingAnalysisEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAnalysisEstimateQuery:
    """Selects pending analysis estimates. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAnalysisEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAnalysisEstimate]) -> list[PendingAnalysisEstimate]:
        matched: list[PendingAnalysisEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_analysis_estimates(
    store: PendingAnalysisEstimateStore,
    query: PendingAnalysisEstimateQuery,
) -> list[PendingAnalysisEstimate]:
    return query.apply(store.list())


class PendingAnalysisEstimateFactor(Protocol):
    """One step of the pending analysis estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAnalysisEstimate, value: float) -> float: ...


@dataclass
class TieredPendingAnalysisEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingAnalysisEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingAnalysisEstimateCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PendingAnalysisEstimate, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class ChannelPendingAnalysisEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingAnalysisEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingAnalysisEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingAnalysisEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingAnalysisEstimateEngine:
    """Runs the pending analysis estimate steps in order and keeps a trace of each."""

    steps: list[PendingAnalysisEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingAnalysisEstimate) -> float:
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

    def evaluate_all(self, items: list[PendingAnalysisEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_analysis_estimate_engine() -> PendingAnalysisEstimateEngine:
    return PendingAnalysisEstimateEngine(
        steps=[TieredPendingAnalysisEstimateAdjuster(bounds=[1902.0, 8033.0, 8305.0], rates=[0.86, 0.86, 1.2]), PendingAnalysisEstimateCeilingOffsetAdjuster(weight=1.92), ChannelPendingAnalysisEstimateAdjuster(factors={"online": 1.22}), MinimumPendingAnalysisEstimateAdjuster(minimum=30.0)],
        trace=[],
        floor=3.9,
        ceiling=28711.8,
    )


@dataclass
class PendingAnalysisEstimateReport:
    """Totals of pending analysis estimates by channel."""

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


def build_pending_analysis_estimate_report(
    title: str,
    items: list[PendingAnalysisEstimate],
    clock: Clock,
) -> PendingAnalysisEstimateReport:
    groups: dict[str, list[PendingAnalysisEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingAnalysisEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingAnalysisEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_analysis_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_analysis_estimate(score: float) -> str:
    """Names the band a pending analysis estimate score falls in."""
    if score < 25.6:
        return "high"
    if score < 36.4:
        return "ok"
    return "elevated"


def summarize_legacy_guardrail_groups_for_estimate(items: list[LegacyGuardrailGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_pending_analysis_estimates_from_group(
    items: list[LegacyGuardrailGroup],
) -> list[PendingAnalysisEstimate]:
    out: list[PendingAnalysisEstimate] = []
    for item in items:
        derived = new_pending_analysis_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_pending_analysis_estimate(item: PendingAnalysisEstimate) -> str:
    return legacy_guardrail_group_bucket(item.measured_value())
