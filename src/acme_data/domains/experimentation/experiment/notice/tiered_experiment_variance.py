"""Tiered experiment variances: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredExperimentVarianceStatus(StrEnum):
    """Where a tiered experiment variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredExperimentVariance:
    """A tiered experiment variance as the experiment team keeps it."""

    code: str
    title: str
    cost: float
    segment: str
    summary: str
    timezone: str
    status: TieredExperimentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExperimentVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredExperimentVarianceStatus) -> bool:
        match self.status:
            case TieredExperimentVarianceStatus.DRAFT:
                return next_ == TieredExperimentVarianceStatus.SUSPENDED
            case TieredExperimentVarianceStatus.PENDING:
                return next_ == TieredExperimentVarianceStatus.ACTIVE
            case TieredExperimentVarianceStatus.ACTIVE:
                match next_:
                    case TieredExperimentVarianceStatus.SUSPENDED | TieredExperimentVarianceStatus.CLOSED:
                        return True
                return False
            case TieredExperimentVarianceStatus.SUSPENDED:
                match next_:
                    case TieredExperimentVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExperimentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered experiment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered experiment variance'} {self.code}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> TieredExperimentVariance:
        return TieredExperimentVariance(
            code=self.code,
            title=self.title,
            cost=self.cost,
            segment=self.segment,
            summary=self.summary,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_experiment_variance(code: str, title: str) -> TieredExperimentVariance:
    """Starts a tiered experiment variance in status draft."""
    return TieredExperimentVariance(
        code=code,
        title=title,
        cost=0.0,
        segment="",
        summary="",
        timezone="",
        status=TieredExperimentVarianceStatus.DRAFT,
    )


class TieredExperimentVarianceStore(Protocol):
    """Keeps tiered experiment variances by code."""

    def find(self, code: str) -> TieredExperimentVariance | None: ...

    def save(self, item: TieredExperimentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExperimentVariance]: ...


@dataclass
class MemoryTieredExperimentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExperimentVariance]
    order: list[str]

    def find(self, code: str) -> TieredExperimentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExperimentVariance) -> None:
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

    def list(self) -> list[TieredExperimentVariance]:
        out: list[TieredExperimentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_experiment_variance_store() -> TieredExperimentVarianceStore:
    return MemoryTieredExperimentVarianceStore(items={}, order=[])


@dataclass
class CachedTieredExperimentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExperimentVarianceStore
    entries: dict[str, TieredExperimentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExperimentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExperimentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExperimentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExperimentVariance]:
        return self.inner.list()


def new_cached_tiered_experiment_variance_store(
    inner: MemoryTieredExperimentVarianceStore,
    ttl: int,
    clock: Clock,
) -> TieredExperimentVarianceStore:
    return CachedTieredExperimentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExperimentVarianceQuery:
    """Selects tiered experiment variances. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExperimentVariance) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExperimentVariance]) -> list[TieredExperimentVariance]:
        matched: list[TieredExperimentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_experiment_variances(
    store: TieredExperimentVarianceStore,
    query: TieredExperimentVarianceQuery,
) -> list[TieredExperimentVariance]:
    return query.apply(store.list())


class TieredExperimentVarianceFactor(Protocol):
    """One step of the tiered experiment variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExperimentVariance, value: float) -> float: ...


@dataclass
class TieredTieredExperimentVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredExperimentVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredExperimentVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExperimentVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentTieredExperimentVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredExperimentVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExperimentVarianceCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TieredExperimentVariance, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredExperimentVarianceEngine:
    """Runs the tiered experiment variance steps in order and keeps a trace of each."""

    steps: list[TieredExperimentVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredExperimentVariance) -> float:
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

    def evaluate_all(self, items: list[TieredExperimentVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_experiment_variance_engine() -> TieredExperimentVarianceEngine:
    return TieredExperimentVarianceEngine(
        steps=[TieredTieredExperimentVarianceAdjuster(bounds=[423.0, 923.0], rates=[0.97, 0.83]), RoundingTieredExperimentVarianceAdjuster(step=0.5), SegmentTieredExperimentVarianceAdjuster(factors={"south": 1.06, "online": 1.17, "west": 0.87}), TieredExperimentVarianceCostOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=1.8,
        ceiling=33188.2,
    )


@dataclass
class TieredExperimentVarianceView:
    """How screens and exports show a tiered experiment variance."""

    code_text: str
    title: str
    cost: str
    segment: str
    summary: str
    timezone: str
    status_label: str


def to_tiered_experiment_variance_view(item: TieredExperimentVariance) -> TieredExperimentVarianceView:
    return TieredExperimentVarianceView(
        code_text=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        segment=item.segment,
        summary=item.summary,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_experiment_variance_views(
    items: list[TieredExperimentVariance],
) -> list[TieredExperimentVarianceView]:
    views: list[TieredExperimentVarianceView] = []
    for item in items:
        views.append(to_tiered_experiment_variance_view(item))
    return views


def sum_tiered_experiment_variance_view(view: TieredExperimentVarianceView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


def tiered_experiment_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_tiered_experiment_variance_code(code: str) -> str:
    """Puts a tiered experiment variance code in its canonical TEV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEV-"):
        return clean
    return f"TEV-{clean.replace(' ', '-')}"
