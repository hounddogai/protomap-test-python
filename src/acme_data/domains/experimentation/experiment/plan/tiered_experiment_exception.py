"""Tiered experiment exceptions: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredExperimentExceptionStatus(StrEnum):
    """Where a tiered experiment exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredExperimentException:
    """One tiered experiment exception, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    version: int
    ceiling: float
    attributes: dict[str, str]
    amount: float
    category: str
    region: str
    status: TieredExperimentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExperimentExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredExperimentExceptionStatus) -> bool:
        match self.status:
            case TieredExperimentExceptionStatus.NEW:
                return next_ == TieredExperimentExceptionStatus.RUNNING or next_ == TieredExperimentExceptionStatus.DONE
            case TieredExperimentExceptionStatus.QUEUED:
                match next_:
                    case TieredExperimentExceptionStatus.RUNNING:
                        return True
                return False
            case TieredExperimentExceptionStatus.RUNNING:
                match next_:
                    case TieredExperimentExceptionStatus.DONE | TieredExperimentExceptionStatus.FAILED:
                        return True
                return False
            case TieredExperimentExceptionStatus.DONE:
                match next_:
                    case TieredExperimentExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExperimentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered experiment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.version) - self.amount, 2)

    def copy(self) -> TieredExperimentException:
        return TieredExperimentException(
            code=self.code,
            name=self.name,
            column=self.column,
            version=self.version,
            ceiling=self.ceiling,
            attributes=self.attributes,
            amount=self.amount,
            category=self.category,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_experiment_exception(code: str, name: str) -> TieredExperimentException:
    """Starts a tiered experiment exception in status new."""
    return TieredExperimentException(
        code=code,
        name=name,
        column="",
        version=0,
        ceiling=0.0,
        attributes={},
        amount=0.0,
        category="",
        region="",
        status=TieredExperimentExceptionStatus.NEW,
    )


class TieredExperimentExceptionStore(Protocol):
    """Keeps tiered experiment exceptions by code."""

    def find(self, code: str) -> TieredExperimentException | None: ...

    def save(self, item: TieredExperimentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExperimentException]: ...


@dataclass
class MemoryTieredExperimentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExperimentException]
    order: list[str]

    def find(self, code: str) -> TieredExperimentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExperimentException) -> None:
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

    def list(self) -> list[TieredExperimentException]:
        out: list[TieredExperimentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_experiment_exception_store() -> TieredExperimentExceptionStore:
    return MemoryTieredExperimentExceptionStore(items={}, order=[])


@dataclass
class CachedTieredExperimentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExperimentExceptionStore
    entries: dict[str, TieredExperimentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExperimentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExperimentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExperimentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExperimentException]:
        return self.inner.list()


def new_cached_tiered_experiment_exception_store(
    inner: MemoryTieredExperimentExceptionStore,
    ttl: int,
    clock: Clock,
) -> TieredExperimentExceptionStore:
    return CachedTieredExperimentExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExperimentExceptionQuery:
    """Selects tiered experiment exceptions. Empty fields match all."""

    category: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExperimentException) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExperimentException]) -> list[TieredExperimentException]:
        matched: list[TieredExperimentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_experiment_exceptions(
    store: TieredExperimentExceptionStore,
    query: TieredExperimentExceptionQuery,
) -> list[TieredExperimentException]:
    return query.apply(store.list())


class TieredExperimentExceptionAdjuster(Protocol):
    """One step of the tiered experiment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExperimentException, value: float) -> float: ...


@dataclass
class PercentTieredExperimentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredExperimentExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredExperimentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredExperimentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryTieredExperimentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredExperimentExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredExperimentException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExperimentExceptionEngine:
    """Runs the tiered experiment exception steps in order and keeps a trace of each."""

    steps: list[TieredExperimentExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredExperimentException) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExperimentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_experiment_exception_engine(flags: Registry) -> TieredExperimentExceptionEngine:
    return TieredExperimentExceptionEngine(
        steps=[PercentTieredExperimentExceptionAdjuster(percent=20.1), RoundingTieredExperimentExceptionAdjuster(step=1.0), FlaggedTieredExperimentExceptionAdjuster(flags=flags, flag="tiered-experiment-exception-capped", percent=7.8), TieredTieredExperimentExceptionAdjuster(bounds=[4259.0, 6665.0, 7722.0], rates=[0.86, 0.82, 1.11]), CategoryTieredExperimentExceptionAdjuster(factors={"online": 0.71, "east": 0.71, "south": 1.34}), MinimumTieredExperimentExceptionAdjuster(minimum=29.7)],
        trace=[],
        floor=0.8,
        ceiling=71671.9,
    )


@dataclass
class TieredExperimentExceptionReport:
    """Totals of tiered experiment exceptions by category."""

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


def build_tiered_experiment_exception_report(
    title: str,
    items: list[TieredExperimentException],
    clock: Clock,
) -> TieredExperimentExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredExperimentExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_experiment_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_tiered_experiment_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
