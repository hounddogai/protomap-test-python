"""Legacy profile summaries: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.milestone.capped_quarantine_threshold import (
    CappedQuarantineThreshold,
    classify_capped_quarantine_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyProfileSummaryStatus(StrEnum):
    """Where a legacy profile summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyProfileSummary:
    """A legacy profile summary as the profile team keeps it."""

    code: str
    name: str
    rate: float
    drift: float
    archived: bool
    model_id: str
    cost: float
    category: str
    sequence: int
    status: LegacyProfileSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileSummaryStatus) -> bool:
        match self.status:
            case LegacyProfileSummaryStatus.REQUESTED:
                return next_ == LegacyProfileSummaryStatus.GRANTED
            case LegacyProfileSummaryStatus.GRANTED:
                return next_ == LegacyProfileSummaryStatus.REVOKED or next_ == LegacyProfileSummaryStatus.EXPIRED
            case LegacyProfileSummaryStatus.REVOKED:
                return next_ == LegacyProfileSummaryStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyProfileSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(self.rate * self.drift, 2)

    def copy(self) -> LegacyProfileSummary:
        return LegacyProfileSummary(
            code=self.code,
            name=self.name,
            rate=self.rate,
            drift=self.drift,
            archived=self.archived,
            model_id=self.model_id,
            cost=self.cost,
            category=self.category,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_profile_summary(code: str, name: str) -> LegacyProfileSummary:
    """Starts a legacy profile summary in status requested."""
    return LegacyProfileSummary(
        code=code,
        name=name,
        rate=0.0,
        drift=0.0,
        archived=False,
        model_id="",
        cost=0.0,
        category="",
        sequence=0,
        status=LegacyProfileSummaryStatus.REQUESTED,
    )


class LegacyProfileSummaryStore(Protocol):
    """Keeps legacy profile summaries by code."""

    def find(self, code: str) -> LegacyProfileSummary | None: ...

    def save(self, item: LegacyProfileSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileSummary]: ...


@dataclass
class MemoryLegacyProfileSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileSummary]
    order: list[str]

    def find(self, code: str) -> LegacyProfileSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileSummary) -> None:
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

    def list(self) -> list[LegacyProfileSummary]:
        out: list[LegacyProfileSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_summary_store() -> LegacyProfileSummaryStore:
    return MemoryLegacyProfileSummaryStore(items={}, order=[])


@dataclass
class CachedLegacyProfileSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileSummaryStore
    entries: dict[str, LegacyProfileSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileSummary]:
        return self.inner.list()


def new_cached_legacy_profile_summary_store(
    inner: MemoryLegacyProfileSummaryStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileSummaryStore:
    return CachedLegacyProfileSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileSummaryQuery:
    """Selects legacy profile summaries. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileSummary]) -> list[LegacyProfileSummary]:
        matched: list[LegacyProfileSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_summaries(
    store: LegacyProfileSummaryStore,
    query: LegacyProfileSummaryQuery,
) -> list[LegacyProfileSummary]:
    return query.apply(store.list())


class LegacyProfileSummaryAdjuster(Protocol):
    """One step of the legacy profile summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyProfileSummary, value: float) -> float: ...


@dataclass
class CapLegacyProfileSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyProfileSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyProfileSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyProfileSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryLegacyProfileSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyProfileSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyProfileSummaryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: LegacyProfileSummary, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class LegacyProfileSummaryEngine:
    """Runs the legacy profile summary steps in order and keeps a trace of each."""

    steps: list[LegacyProfileSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyProfileSummary) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LegacyProfileSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_profile_summary_engine() -> LegacyProfileSummaryEngine:
    return LegacyProfileSummaryEngine(
        steps=[CapLegacyProfileSummaryAdjuster(cap=2001.0), MinimumLegacyProfileSummaryAdjuster(minimum=47.6), CategoryLegacyProfileSummaryAdjuster(factors={"north": 0.98}), LegacyProfileSummaryRateOffsetAdjuster(weight=0.16)],
        trace=[],
        floor=4.9,
        ceiling=48698.4,
    )


@dataclass
class LegacyProfileSummaryReport:
    """Totals of legacy profile summaries by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_legacy_profile_summary_report(
    title: str,
    items: list[LegacyProfileSummary],
    clock: Clock,
) -> LegacyProfileSummaryReport:
    groups: dict[str, list[LegacyProfileSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyProfileSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return LegacyProfileSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_profile_summary(score: float) -> str:
    """Names the band a legacy profile summary score falls in."""
    if score < 24.6:
        return "watch"
    if score < 49.3:
        return "low"
    if score < 89.1:
        return "ok"
    return "critical"


def legacy_profile_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_capped_quarantine_thresholds_for_summary(items: list[CappedQuarantineThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_legacy_profile_summaries_from_threshold(
    items: list[CappedQuarantineThreshold],
) -> list[LegacyProfileSummary]:
    out: list[LegacyProfileSummary] = []
    for item in items:
        derived = new_legacy_profile_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_legacy_profile_summary(item: LegacyProfileSummary) -> str:
    return classify_capped_quarantine_threshold(item.projected_volume())
