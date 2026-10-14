"""Fallback cursor variances: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCursorVarianceStatus(StrEnum):
    """Where a fallback cursor variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackCursorVariance:
    """A fallback cursor variance as the cursor team keeps it."""

    code: str
    name: str
    dataset_id: str
    attempts: int
    priority: int
    bytes_scanned: int
    status: FallbackCursorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCursorVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackCursorVarianceStatus) -> bool:
        match self.status:
            case FallbackCursorVarianceStatus.CREATED:
                match next_:
                    case FallbackCursorVarianceStatus.VALIDATED | FallbackCursorVarianceStatus.PUBLISHED:
                        return True
                return False
            case FallbackCursorVarianceStatus.VALIDATED:
                match next_:
                    case FallbackCursorVarianceStatus.PUBLISHED:
                        return True
                return False
            case FallbackCursorVarianceStatus.PUBLISHED:
                return next_ == FallbackCursorVarianceStatus.RETIRED
        return False

    def move_to(self, next_: FallbackCursorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback cursor variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback cursor variance'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.priority) * float(self.attempts), 2)

    def copy(self) -> FallbackCursorVariance:
        return FallbackCursorVariance(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            attempts=self.attempts,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_cursor_variance(code: str, name: str) -> FallbackCursorVariance:
    """Starts a fallback cursor variance in status created."""
    return FallbackCursorVariance(
        code=code,
        name=name,
        dataset_id="",
        attempts=0,
        priority=0,
        bytes_scanned=0,
        status=FallbackCursorVarianceStatus.CREATED,
    )


class FallbackCursorVarianceStore(Protocol):
    """Keeps fallback cursor variances by code."""

    def find(self, code: str) -> FallbackCursorVariance | None: ...

    def save(self, item: FallbackCursorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCursorVariance]: ...


@dataclass
class MemoryFallbackCursorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCursorVariance]
    order: list[str]

    def find(self, code: str) -> FallbackCursorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCursorVariance) -> None:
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

    def list(self) -> list[FallbackCursorVariance]:
        out: list[FallbackCursorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_cursor_variance_store() -> FallbackCursorVarianceStore:
    return MemoryFallbackCursorVarianceStore(items={}, order=[])


@dataclass
class CachedFallbackCursorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCursorVarianceStore
    entries: dict[str, FallbackCursorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCursorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCursorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCursorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCursorVariance]:
        return self.inner.list()


def new_cached_fallback_cursor_variance_store(
    inner: MemoryFallbackCursorVarianceStore,
    ttl: int,
    clock: Clock,
) -> FallbackCursorVarianceStore:
    return CachedFallbackCursorVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCursorVarianceQuery:
    """Selects fallback cursor variances. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCursorVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCursorVariance]) -> list[FallbackCursorVariance]:
        matched: list[FallbackCursorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_cursor_variances(
    store: FallbackCursorVarianceStore,
    query: FallbackCursorVarianceQuery,
) -> list[FallbackCursorVariance]:
    return query.apply(store.list())


class FallbackCursorVarianceFactor(Protocol):
    """One step of the fallback cursor variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCursorVariance, value: float) -> float: ...


@dataclass
class FallbackCursorVarianceBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: FallbackCursorVariance, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumFallbackCursorVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackCursorVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingFallbackCursorVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackCursorVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameFallbackCursorVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackCursorVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackCursorVarianceEngine:
    """Runs the fallback cursor variance steps in order and keeps a trace of each."""

    steps: list[FallbackCursorVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackCursorVariance) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[FallbackCursorVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_cursor_variance_engine() -> FallbackCursorVarianceEngine:
    return FallbackCursorVarianceEngine(
        steps=[FallbackCursorVarianceBytesScannedOffsetAdjuster(weight=0.96), MinimumFallbackCursorVarianceAdjuster(minimum=35.6), RoundingFallbackCursorVarianceAdjuster(step=0.05), NameFallbackCursorVarianceAdjuster(factors={"north": 1.13, "retail": 1.33})],
        trace=[],
        floor=4.1,
        ceiling=14443.8,
    )


@dataclass
class FallbackCursorVarianceReport:
    """Totals of fallback cursor variances by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_fallback_cursor_variance_report(
    title: str,
    items: list[FallbackCursorVariance],
    clock: Clock,
) -> FallbackCursorVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCursorVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_cursor_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77423.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77423.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_cursor_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-cursor-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_fallback_cursor_variance_code(code: str) -> str:
    """Puts a fallback cursor variance code in its canonical FCV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCV-"):
        return clean
    return f"FCV-{clean.replace(' ', '-')}"
