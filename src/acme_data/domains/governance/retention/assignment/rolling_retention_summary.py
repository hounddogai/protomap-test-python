"""Rolling retention summaries: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingRetentionSummaryStatus(StrEnum):
    """Where a rolling retention summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingRetentionSummary:
    """The record of a rolling retention summary and its current status."""

    code: str
    label: str
    tags: list[str]
    created_at: int
    sequence: int
    country: str
    title: str
    category: str
    status: RollingRetentionSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRetentionSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingRetentionSummaryStatus) -> bool:
        match self.status:
            case RollingRetentionSummaryStatus.OPEN:
                match next_:
                    case RollingRetentionSummaryStatus.RESOLVED | RollingRetentionSummaryStatus.REOPENED:
                        return True
                return False
            case RollingRetentionSummaryStatus.IN_REVIEW:
                match next_:
                    case RollingRetentionSummaryStatus.RESOLVED | RollingRetentionSummaryStatus.REOPENED:
                        return True
                return False
            case RollingRetentionSummaryStatus.RESOLVED:
                return next_ == RollingRetentionSummaryStatus.REOPENED or next_ == RollingRetentionSummaryStatus.ARCHIVED
            case RollingRetentionSummaryStatus.REOPENED:
                match next_:
                    case RollingRetentionSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingRetentionSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling retention summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling retention summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.sequence) - float(self.created_at), 2)

    def copy(self) -> RollingRetentionSummary:
        return RollingRetentionSummary(
            code=self.code,
            label=self.label,
            tags=self.tags,
            created_at=self.created_at,
            sequence=self.sequence,
            country=self.country,
            title=self.title,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_retention_summary(code: str, label: str) -> RollingRetentionSummary:
    """Starts a rolling retention summary in status open."""
    return RollingRetentionSummary(
        code=code,
        label=label,
        tags=[],
        created_at=0,
        sequence=0,
        country="",
        title="",
        category="",
        status=RollingRetentionSummaryStatus.OPEN,
    )


class RollingRetentionSummaryStore(Protocol):
    """Keeps rolling retention summaries by code."""

    def find(self, code: str) -> RollingRetentionSummary | None: ...

    def save(self, item: RollingRetentionSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRetentionSummary]: ...


@dataclass
class MemoryRollingRetentionSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRetentionSummary]
    order: list[str]

    def find(self, code: str) -> RollingRetentionSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRetentionSummary) -> None:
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

    def list(self) -> list[RollingRetentionSummary]:
        out: list[RollingRetentionSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_retention_summary_store() -> RollingRetentionSummaryStore:
    return MemoryRollingRetentionSummaryStore(items={}, order=[])


@dataclass
class CachedRollingRetentionSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRetentionSummaryStore
    entries: dict[str, RollingRetentionSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRetentionSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRetentionSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRetentionSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRetentionSummary]:
        return self.inner.list()


def new_cached_rolling_retention_summary_store(
    inner: MemoryRollingRetentionSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollingRetentionSummaryStore:
    return CachedRollingRetentionSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRetentionSummaryQuery:
    """Selects rolling retention summaries. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRetentionSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRetentionSummary]) -> list[RollingRetentionSummary]:
        matched: list[RollingRetentionSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_retention_summaries(
    store: RollingRetentionSummaryStore,
    query: RollingRetentionSummaryQuery,
) -> list[RollingRetentionSummary]:
    return query.apply(store.list())


class RollingRetentionSummaryStep(Protocol):
    """One step of the rolling retention summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingRetentionSummary, value: float) -> float: ...


@dataclass
class CountryRollingRetentionSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RollingRetentionSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRollingRetentionSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingRetentionSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingRetentionSummarySequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: RollingRetentionSummary, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class RoundingRollingRetentionSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingRetentionSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingRetentionSummaryEngine:
    """Runs the rolling retention summary steps in order and keeps a trace of each."""

    steps: list[RollingRetentionSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingRetentionSummary) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RollingRetentionSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_retention_summary_engine() -> RollingRetentionSummaryEngine:
    return RollingRetentionSummaryEngine(
        steps=[CountryRollingRetentionSummaryAdjuster(factors={"retail": 0.81, "west": 1.1, "central": 0.83}), PercentRollingRetentionSummaryAdjuster(percent=2.6), RollingRetentionSummarySequenceOffsetAdjuster(weight=0.11), RoundingRollingRetentionSummaryAdjuster(step=5.0)],
        trace=[],
        floor=2.9,
        ceiling=68267.9,
    )


@dataclass
class RollingRetentionSummaryReport:
    """Totals of rolling retention summaries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rolling_retention_summary_report(
    title: str,
    items: list[RollingRetentionSummary],
    clock: Clock,
) -> RollingRetentionSummaryReport:
    groups: dict[str, list[RollingRetentionSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingRetentionSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RollingRetentionSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_retention_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rolling_retention_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_rolling_retention_summary(score: float) -> str:
    """Names the band a rolling retention summary score falls in."""
    if score < 23.7:
        return "watch"
    if score < 25.7:
        return "ok"
    if score < 78.5:
        return "low"
    return "medium"


def probe_rolling_retention_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-retention-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
