"""Dead letter estimates: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterEstimateStatus(StrEnum):
    """Where a dead letter estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterEstimate:
    """A dead letter estimate. Its code is unique within a tenant."""

    code: str
    title: str
    partition: str
    maximum: float
    revision: int
    row_count: int
    priority: int
    status: DeadLetterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterEstimateStatus) -> bool:
        match self.status:
            case DeadLetterEstimateStatus.REQUESTED:
                return next_ == DeadLetterEstimateStatus.REVOKED
            case DeadLetterEstimateStatus.GRANTED:
                return next_ == DeadLetterEstimateStatus.REVOKED
            case DeadLetterEstimateStatus.REVOKED:
                return next_ == DeadLetterEstimateStatus.EXPIRED
        return False

    def move_to(self, next_: DeadLetterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.row_count) * self.maximum, 2)

    def copy(self) -> DeadLetterEstimate:
        return DeadLetterEstimate(
            code=self.code,
            title=self.title,
            partition=self.partition,
            maximum=self.maximum,
            revision=self.revision,
            row_count=self.row_count,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dead_letter_estimate(code: str, title: str) -> DeadLetterEstimate:
    """Starts a dead letter estimate in status requested."""
    return DeadLetterEstimate(
        code=code,
        title=title,
        partition="",
        maximum=0.0,
        revision=0,
        row_count=0,
        priority=0,
        status=DeadLetterEstimateStatus.REQUESTED,
    )


class DeadLetterEstimateStore(Protocol):
    """Keeps dead letter estimates by code."""

    def find(self, code: str) -> DeadLetterEstimate | None: ...

    def save(self, item: DeadLetterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterEstimate]: ...


@dataclass
class MemoryDeadLetterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterEstimate]
    order: list[str]

    def find(self, code: str) -> DeadLetterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterEstimate) -> None:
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

    def list(self) -> list[DeadLetterEstimate]:
        out: list[DeadLetterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_estimate_store() -> DeadLetterEstimateStore:
    return MemoryDeadLetterEstimateStore(items={}, order=[])


@dataclass
class CachedDeadLetterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterEstimateStore
    entries: dict[str, DeadLetterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterEstimate]:
        return self.inner.list()


def new_cached_dead_letter_estimate_store(
    inner: MemoryDeadLetterEstimateStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterEstimateStore:
    return CachedDeadLetterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterEstimateQuery:
    """Selects dead letter estimates. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterEstimate]) -> list[DeadLetterEstimate]:
        matched: list[DeadLetterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_estimates(
    store: DeadLetterEstimateStore,
    query: DeadLetterEstimateQuery,
) -> list[DeadLetterEstimate]:
    return query.apply(store.list())


class DeadLetterEstimateFactor(Protocol):
    """One step of the dead letter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterEstimate, value: float) -> float: ...


@dataclass
class RoundingDeadLetterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterEstimateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DeadLetterEstimate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredDeadLetterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDeadLetterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDeadLetterEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterEstimateEngine:
    """Runs the dead letter estimate steps in order and keeps a trace of each."""

    steps: list[DeadLetterEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeadLetterEstimate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DeadLetterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dead_letter_estimate_engine() -> DeadLetterEstimateEngine:
    return DeadLetterEstimateEngine(
        steps=[RoundingDeadLetterEstimateAdjuster(step=1.0), DeadLetterEstimateRowCountOffsetAdjuster(weight=0.9), TieredDeadLetterEstimateAdjuster(bounds=[2771.0, 4067.0, 6749.0], rates=[1.19, 1.18, 1.05]), MinimumDeadLetterEstimateAdjuster(minimum=30.0), CapDeadLetterEstimateAdjuster(cap=18377.0)],
        trace=[],
        floor=2.7,
        ceiling=20035.4,
    )


@dataclass
class DeadLetterEstimateReport:
    """Totals of dead letter estimates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_dead_letter_estimate_report(
    title: str,
    items: list[DeadLetterEstimate],
    clock: Clock,
) -> DeadLetterEstimateReport:
    groups: dict[str, list[DeadLetterEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return DeadLetterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_dead_letter_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
