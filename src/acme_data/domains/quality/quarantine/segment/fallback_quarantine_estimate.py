"""Fallback quarantine estimates: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackQuarantineEstimateStatus(StrEnum):
    """Where a fallback quarantine estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackQuarantineEstimate:
    """One fallback quarantine estimate, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    label: str
    weight: float
    external_ref: str
    ends_at: int
    currency: str
    archived: bool
    rate: float
    status: FallbackQuarantineEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQuarantineEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackQuarantineEstimateStatus) -> bool:
        match self.status:
            case FallbackQuarantineEstimateStatus.IDLE:
                return next_ == FallbackQuarantineEstimateStatus.DRAINING or next_ == FallbackQuarantineEstimateStatus.STOPPED
            case FallbackQuarantineEstimateStatus.WARMING:
                match next_:
                    case FallbackQuarantineEstimateStatus.READY | FallbackQuarantineEstimateStatus.STOPPED:
                        return True
                return False
            case FallbackQuarantineEstimateStatus.READY:
                match next_:
                    case FallbackQuarantineEstimateStatus.DRAINING:
                        return True
                return False
            case FallbackQuarantineEstimateStatus.DRAINING:
                return next_ == FallbackQuarantineEstimateStatus.STOPPED
        return False

    def move_to(self, next_: FallbackQuarantineEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback quarantine estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) * self.rate, 2)

    def copy(self) -> FallbackQuarantineEstimate:
        return FallbackQuarantineEstimate(
            code=self.code,
            title=self.title,
            unit=self.unit,
            label=self.label,
            weight=self.weight,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            currency=self.currency,
            archived=self.archived,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_quarantine_estimate(code: str, title: str) -> FallbackQuarantineEstimate:
    """Starts a fallback quarantine estimate in status idle."""
    return FallbackQuarantineEstimate(
        code=code,
        title=title,
        unit="",
        label="",
        weight=0.0,
        external_ref="",
        ends_at=0,
        currency="",
        archived=False,
        rate=0.0,
        status=FallbackQuarantineEstimateStatus.IDLE,
    )


class FallbackQuarantineEstimateStore(Protocol):
    """Keeps fallback quarantine estimates by code."""

    def find(self, code: str) -> FallbackQuarantineEstimate | None: ...

    def save(self, item: FallbackQuarantineEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQuarantineEstimate]: ...


@dataclass
class MemoryFallbackQuarantineEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQuarantineEstimate]
    order: list[str]

    def find(self, code: str) -> FallbackQuarantineEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQuarantineEstimate) -> None:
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

    def list(self) -> list[FallbackQuarantineEstimate]:
        out: list[FallbackQuarantineEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_quarantine_estimate_store() -> FallbackQuarantineEstimateStore:
    return MemoryFallbackQuarantineEstimateStore(items={}, order=[])


@dataclass
class CachedFallbackQuarantineEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQuarantineEstimateStore
    entries: dict[str, FallbackQuarantineEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQuarantineEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQuarantineEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQuarantineEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQuarantineEstimate]:
        return self.inner.list()


def new_cached_fallback_quarantine_estimate_store(
    inner: MemoryFallbackQuarantineEstimateStore,
    ttl: int,
    clock: Clock,
) -> FallbackQuarantineEstimateStore:
    return CachedFallbackQuarantineEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQuarantineEstimateQuery:
    """Selects fallback quarantine estimates. Empty fields match all."""

    unit: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQuarantineEstimate) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQuarantineEstimate]) -> list[FallbackQuarantineEstimate]:
        matched: list[FallbackQuarantineEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_quarantine_estimates(
    store: FallbackQuarantineEstimateStore,
    query: FallbackQuarantineEstimateQuery,
) -> list[FallbackQuarantineEstimate]:
    return query.apply(store.list())


class FallbackQuarantineEstimateModifier(Protocol):
    """One step of the fallback quarantine estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float: ...


@dataclass
class TieredFallbackQuarantineEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackQuarantineEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackQuarantineEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitFallbackQuarantineEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackQuarantineEstimateEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingFallbackQuarantineEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackQuarantineEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackQuarantineEstimateEngine:
    """Runs the fallback quarantine estimate steps in order and keeps a trace of each."""

    steps: list[FallbackQuarantineEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackQuarantineEstimate) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[FallbackQuarantineEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_quarantine_estimate_engine(flags: Registry) -> FallbackQuarantineEstimateEngine:
    return FallbackQuarantineEstimateEngine(
        steps=[TieredFallbackQuarantineEstimateAdjuster(bounds=[2127.0, 4317.0, 5837.0, 5877.0], rates=[1.15, 1.12, 1.2, 1.13]), FlaggedFallbackQuarantineEstimateAdjuster(flags=flags, flag="fallback-quarantine-estimate-strict", percent=-10.0), MinimumFallbackQuarantineEstimateAdjuster(minimum=33.8), UnitFallbackQuarantineEstimateAdjuster(factors={"central": 0.79, "north": 1.28}), FallbackQuarantineEstimateEndsAtOffsetAdjuster(weight=1.82), RoundingFallbackQuarantineEstimateAdjuster(step=0.5)],
        trace=[],
        floor=0.2,
        ceiling=62861.2,
    )


@dataclass
class FallbackQuarantineEstimateView:
    """How screens and exports show a fallback quarantine estimate."""

    code: str
    title: str
    unit_text: str
    label: str
    weight: str
    external_ref: str
    ends_at: str
    currency: str
    archived_text: str
    rate_text: str
    status_label: str


def to_fallback_quarantine_estimate_view(item: FallbackQuarantineEstimate) -> FallbackQuarantineEstimateView:
    return FallbackQuarantineEstimateView(
        code=item.code,
        title=truncate(item.title, 80),
        unit_text=truncate(item.unit, 80),
        label=item.label,
        weight=format(item.weight, ".2f"),
        external_ref=item.external_ref,
        ends_at=str(item.ends_at),
        currency=truncate(item.currency, 64),
        archived_text=f"{item.archived}",
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_quarantine_estimate_views(
    items: list[FallbackQuarantineEstimate],
) -> list[FallbackQuarantineEstimateView]:
    views: list[FallbackQuarantineEstimateView] = []
    for item in items:
        views.append(to_fallback_quarantine_estimate_view(item))
    return views


def sum_fallback_quarantine_estimate_view(view: FallbackQuarantineEstimateView) -> float:
    parsed_weight = float(view.weight)
    parsed_ends_at = int(view.ends_at)
    parsed_rate = float(view.rate_text)
    return parsed_weight + float(parsed_ends_at) + parsed_rate


def probe_fallback_quarantine_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-quarantine-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_quarantine_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_quarantine_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49087.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49087.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_quarantine_estimate(score: float) -> str:
    """Names the band a fallback quarantine estimate score falls in."""
    if score < 30.5:
        return "ok"
    if score < 34.8:
        return "medium"
    if score < 69.0:
        return "critical"
    if score < 79.1:
        return "watch"
    return "low"
