"""Budget targets: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.digest.primary_idle_cluster_target import (
    PrimaryIdleClusterTarget,
    classify_primary_idle_cluster_target,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BudgetTargetStatus(StrEnum):
    """Where a budget target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BudgetTarget:
    """One budget target, with what the planners need to act on it."""

    code: str
    name: str
    bytes_scanned: int
    budget: float
    description: str
    feature_name: str
    currency: str
    revision: int
    score: float
    window_days: int
    status: BudgetTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetTargetStatus) -> bool:
        match self.status:
            case BudgetTargetStatus.REQUESTED:
                match next_:
                    case BudgetTargetStatus.GRANTED | BudgetTargetStatus.EXPIRED:
                        return True
                return False
            case BudgetTargetStatus.GRANTED:
                return next_ == BudgetTargetStatus.REVOKED
            case BudgetTargetStatus.REVOKED:
                return next_ == BudgetTargetStatus.EXPIRED
        return False

    def move_to(self, next_: BudgetTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.score, 2)

    def copy(self) -> BudgetTarget:
        return BudgetTarget(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            description=self.description,
            feature_name=self.feature_name,
            currency=self.currency,
            revision=self.revision,
            score=self.score,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_budget_target(code: str, name: str) -> BudgetTarget:
    """Starts a budget target in status requested."""
    return BudgetTarget(
        code=code,
        name=name,
        bytes_scanned=0,
        budget=0.0,
        description="",
        feature_name="",
        currency="",
        revision=0,
        score=0.0,
        window_days=0,
        status=BudgetTargetStatus.REQUESTED,
    )


class BudgetTargetStore(Protocol):
    """Keeps budget targets by code."""

    def find(self, code: str) -> BudgetTarget | None: ...

    def save(self, item: BudgetTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetTarget]: ...


@dataclass
class MemoryBudgetTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetTarget]
    order: list[str]

    def find(self, code: str) -> BudgetTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetTarget) -> None:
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

    def list(self) -> list[BudgetTarget]:
        out: list[BudgetTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_target_store() -> BudgetTargetStore:
    return MemoryBudgetTargetStore(items={}, order=[])


@dataclass
class CachedBudgetTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetTargetStore
    entries: dict[str, BudgetTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetTarget]:
        return self.inner.list()


def new_cached_budget_target_store(inner: MemoryBudgetTargetStore, ttl: int, clock: Clock) -> BudgetTargetStore:
    return CachedBudgetTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetTargetQuery:
    """Selects budget targets. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetTarget]) -> list[BudgetTarget]:
        matched: list[BudgetTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_targets(store: BudgetTargetStore, query: BudgetTargetQuery) -> list[BudgetTarget]:
    return query.apply(store.list())


class BudgetTargetStep(Protocol):
    """One step of the budget target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetTarget, value: float) -> float: ...


@dataclass
class FlaggedBudgetTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetTargetBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: BudgetTarget, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredBudgetTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BudgetTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBudgetTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BudgetTargetEngine:
    """Runs the budget target steps in order and keeps a trace of each."""

    steps: list[BudgetTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BudgetTarget) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_budget_target_engine(flags: Registry) -> BudgetTargetEngine:
    return BudgetTargetEngine(
        steps=[FlaggedBudgetTargetAdjuster(flags=flags, flag="budget-target-fallback", percent=-0.4), BudgetTargetBytesScannedOffsetAdjuster(weight=1.56), TieredBudgetTargetAdjuster(bounds=[593.0, 8728.0], rates=[0.95, 0.96]), RoundingBudgetTargetAdjuster(step=0.05)],
        trace=[],
        floor=4.3,
        ceiling=60024.7,
    )


def budget_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def budget_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def budget_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_primary_idle_cluster_targets_for_target(items: list[PrimaryIdleClusterTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_budget_targets_from_target(items: list[PrimaryIdleClusterTarget]) -> list[BudgetTarget]:
    out: list[BudgetTarget] = []
    for item in items:
        derived = new_budget_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_budget_target(item: BudgetTarget) -> str:
    return classify_primary_idle_cluster_target(item.effective_exposure())
