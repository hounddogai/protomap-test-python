"""Tiered dead letter digests: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.topic_bundle.default_topic_draft import (
    DefaultTopicDraft,
    classify_default_topic_draft,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredDeadLetterDigestStatus(StrEnum):
    """Where a tiered dead letter digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredDeadLetterDigest:
    """A tiered dead letter digest as the dead letter team keeps it."""

    code: str
    name: str
    created_at: int
    starts_at: int
    segment: str
    unit: str
    status: TieredDeadLetterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeadLetterDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredDeadLetterDigestStatus) -> bool:
        match self.status:
            case TieredDeadLetterDigestStatus.PROPOSED:
                return next_ == TieredDeadLetterDigestStatus.APPROVED or next_ == TieredDeadLetterDigestStatus.REJECTED
            case TieredDeadLetterDigestStatus.APPROVED:
                return next_ == TieredDeadLetterDigestStatus.REJECTED or next_ == TieredDeadLetterDigestStatus.WITHDRAWN
            case TieredDeadLetterDigestStatus.REJECTED:
                match next_:
                    case TieredDeadLetterDigestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TieredDeadLetterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dead letter digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.starts_at) * float(self.created_at), 2)

    def copy(self) -> TieredDeadLetterDigest:
        return TieredDeadLetterDigest(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            starts_at=self.starts_at,
            segment=self.segment,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_dead_letter_digest(code: str, name: str) -> TieredDeadLetterDigest:
    """Starts a tiered dead letter digest in status proposed."""
    return TieredDeadLetterDigest(
        code=code,
        name=name,
        created_at=0,
        starts_at=0,
        segment="",
        unit="",
        status=TieredDeadLetterDigestStatus.PROPOSED,
    )


class TieredDeadLetterDigestStore(Protocol):
    """Keeps tiered dead letter digests by code."""

    def find(self, code: str) -> TieredDeadLetterDigest | None: ...

    def save(self, item: TieredDeadLetterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDeadLetterDigest]: ...


@dataclass
class MemoryTieredDeadLetterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDeadLetterDigest]
    order: list[str]

    def find(self, code: str) -> TieredDeadLetterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDeadLetterDigest) -> None:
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

    def list(self) -> list[TieredDeadLetterDigest]:
        out: list[TieredDeadLetterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_dead_letter_digest_store() -> TieredDeadLetterDigestStore:
    return MemoryTieredDeadLetterDigestStore(items={}, order=[])


@dataclass
class CachedTieredDeadLetterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDeadLetterDigestStore
    entries: dict[str, TieredDeadLetterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDeadLetterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDeadLetterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDeadLetterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDeadLetterDigest]:
        return self.inner.list()


def new_cached_tiered_dead_letter_digest_store(
    inner: MemoryTieredDeadLetterDigestStore,
    ttl: int,
    clock: Clock,
) -> TieredDeadLetterDigestStore:
    return CachedTieredDeadLetterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDeadLetterDigestQuery:
    """Selects tiered dead letter digests. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDeadLetterDigest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDeadLetterDigest]) -> list[TieredDeadLetterDigest]:
        matched: list[TieredDeadLetterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_dead_letter_digests(
    store: TieredDeadLetterDigestStore,
    query: TieredDeadLetterDigestQuery,
) -> list[TieredDeadLetterDigest]:
    return query.apply(store.list())


class TieredDeadLetterDigestFactor(Protocol):
    """One step of the tiered dead letter digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float: ...


@dataclass
class RoundingTieredDeadLetterDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDeadLetterDigestStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredTieredDeadLetterDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredDeadLetterDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredDeadLetterDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDeadLetterDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeadLetterDigestEngine:
    """Runs the tiered dead letter digest steps in order and keeps a trace of each."""

    steps: list[TieredDeadLetterDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredDeadLetterDigest) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[TieredDeadLetterDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_dead_letter_digest_engine() -> TieredDeadLetterDigestEngine:
    return TieredDeadLetterDigestEngine(
        steps=[RoundingTieredDeadLetterDigestAdjuster(step=0.5), TieredDeadLetterDigestStartsAtOffsetAdjuster(weight=0.11), TieredTieredDeadLetterDigestAdjuster(bounds=[1799.0, 2285.0, 7005.0, 8810.0], rates=[0.9, 0.91, 1.14, 1.18]), MinimumTieredDeadLetterDigestAdjuster(minimum=32.8), PercentTieredDeadLetterDigestAdjuster(percent=-3.7)],
        trace=[],
        floor=5.0,
        ceiling=10189.5,
    )


@dataclass
class TieredDeadLetterDigestReport:
    """Totals of tiered dead letter digests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_tiered_dead_letter_digest_report(
    title: str,
    items: list[TieredDeadLetterDigest],
    clock: Clock,
) -> TieredDeadLetterDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredDeadLetterDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_tiered_dead_letter_digest(score: float) -> str:
    """Names the band a tiered dead letter digest score falls in."""
    if score < 3.1:
        return "high"
    if score < 81.7:
        return "low"
    return "watch"


def tiered_dead_letter_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36303.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36303.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_topic_drafts_for_digest(items: list[DefaultTopicDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_tiered_dead_letter_digests_from_draft(items: list[DefaultTopicDraft]) -> list[TieredDeadLetterDigest]:
    out: list[TieredDeadLetterDigest] = []
    for item in items:
        derived = new_tiered_dead_letter_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_tiered_dead_letter_digest(item: TieredDeadLetterDigest) -> str:
    return classify_default_topic_draft(item.projected_value())
