"""Consumer lag variances: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagVarianceStatus(StrEnum):
    """Where a consumer lag variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagVariance:
    """A consumer lag variance. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    score: float
    category: str
    freshness_hours: int
    description: str
    status: ConsumerLagVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagVarianceStatus) -> bool:
        match self.status:
            case ConsumerLagVarianceStatus.PROPOSED:
                return next_ == ConsumerLagVarianceStatus.REJECTED or next_ == ConsumerLagVarianceStatus.WITHDRAWN
            case ConsumerLagVarianceStatus.APPROVED:
                match next_:
                    case ConsumerLagVarianceStatus.REJECTED | ConsumerLagVarianceStatus.WITHDRAWN:
                        return True
                return False
            case ConsumerLagVarianceStatus.REJECTED:
                match next_:
                    case ConsumerLagVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consumer lag variance'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) * self.score, 2)

    def copy(self) -> ConsumerLagVariance:
        return ConsumerLagVariance(
            code=self.code,
            label=self.label,
            country=self.country,
            score=self.score,
            category=self.category,
            freshness_hours=self.freshness_hours,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_consumer_lag_variance(code: str, label: str) -> ConsumerLagVariance:
    """Starts a consumer lag variance in status proposed."""
    return ConsumerLagVariance(
        code=code,
        label=label,
        country="",
        score=0.0,
        category="",
        freshness_hours=0,
        description="",
        status=ConsumerLagVarianceStatus.PROPOSED,
    )


class ConsumerLagVarianceStore(Protocol):
    """Keeps consumer lag variances by code."""

    def find(self, code: str) -> ConsumerLagVariance | None: ...

    def save(self, item: ConsumerLagVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagVariance]: ...


@dataclass
class MemoryConsumerLagVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagVariance]
    order: list[str]

    def find(self, code: str) -> ConsumerLagVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagVariance) -> None:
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

    def list(self) -> list[ConsumerLagVariance]:
        out: list[ConsumerLagVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_variance_store() -> ConsumerLagVarianceStore:
    return MemoryConsumerLagVarianceStore(items={}, order=[])


@dataclass
class CachedConsumerLagVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagVarianceStore
    entries: dict[str, ConsumerLagVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagVariance]:
        return self.inner.list()


def new_cached_consumer_lag_variance_store(
    inner: MemoryConsumerLagVarianceStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagVarianceStore:
    return CachedConsumerLagVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagVarianceQuery:
    """Selects consumer lag variances. Empty fields match all."""

    country: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagVariance]) -> list[ConsumerLagVariance]:
        matched: list[ConsumerLagVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_variances(
    store: ConsumerLagVarianceStore,
    query: ConsumerLagVarianceQuery,
) -> list[ConsumerLagVariance]:
    return query.apply(store.list())


class ConsumerLagVarianceFactor(Protocol):
    """One step of the consumer lag variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagVariance, value: float) -> float: ...


@dataclass
class CountryConsumerLagVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ConsumerLagVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagVarianceFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ConsumerLagVariance, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedConsumerLagVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsumerLagVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsumerLagVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConsumerLagVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagVarianceEngine:
    """Runs the consumer lag variance steps in order and keeps a trace of each."""

    steps: list[ConsumerLagVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagVariance) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[ConsumerLagVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_variance_engine(flags: Registry) -> ConsumerLagVarianceEngine:
    return ConsumerLagVarianceEngine(
        steps=[CountryConsumerLagVarianceAdjuster(factors={"west": 1.34, "online": 1.21, "south": 0.82}), ConsumerLagVarianceFreshnessHoursOffsetAdjuster(weight=1.06), FlaggedConsumerLagVarianceAdjuster(flags=flags, flag="consumer-lag-variance-legacy", percent=1.2), MinimumConsumerLagVarianceAdjuster(minimum=33.4), RoundingConsumerLagVarianceAdjuster(step=0.25)],
        trace=[],
        floor=2.2,
        ceiling=69388.4,
    )


@dataclass
class ConsumerLagVarianceReport:
    """Totals of consumer lag variances by country."""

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


def build_consumer_lag_variance_report(
    title: str,
    items: list[ConsumerLagVariance],
    clock: Clock,
) -> ConsumerLagVarianceReport:
    groups: dict[str, list[ConsumerLagVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ConsumerLagVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19225.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19225.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consumer_lag_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
