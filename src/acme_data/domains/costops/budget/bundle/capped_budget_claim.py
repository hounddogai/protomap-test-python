"""Capped budget claims: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedBudgetClaimStatus(StrEnum):
    """Where a capped budget claim is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedBudgetClaim:
    """A capped budget claim. Its code is unique within a tenant."""

    code: str
    label: str
    currency: str
    amount: float
    retries: int
    unit: str
    status: CappedBudgetClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBudgetClaimStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedBudgetClaimStatus) -> bool:
        match self.status:
            case CappedBudgetClaimStatus.DRAFT:
                return next_ == CappedBudgetClaimStatus.PENDING
            case CappedBudgetClaimStatus.PENDING:
                match next_:
                    case CappedBudgetClaimStatus.ACTIVE:
                        return True
                return False
            case CappedBudgetClaimStatus.ACTIVE:
                match next_:
                    case CappedBudgetClaimStatus.SUSPENDED | CappedBudgetClaimStatus.CLOSED:
                        return True
                return False
            case CappedBudgetClaimStatus.SUSPENDED:
                match next_:
                    case CappedBudgetClaimStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedBudgetClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped budget claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped budget claim'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.amount - float(self.retries), 2)

    def copy(self) -> CappedBudgetClaim:
        return CappedBudgetClaim(
            code=self.code,
            label=self.label,
            currency=self.currency,
            amount=self.amount,
            retries=self.retries,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_budget_claim(code: str, label: str) -> CappedBudgetClaim:
    """Starts a capped budget claim in status draft."""
    return CappedBudgetClaim(
        code=code,
        label=label,
        currency="",
        amount=0.0,
        retries=0,
        unit="",
        status=CappedBudgetClaimStatus.DRAFT,
    )


class CappedBudgetClaimStore(Protocol):
    """Keeps capped budget claims by code."""

    def find(self, code: str) -> CappedBudgetClaim | None: ...

    def save(self, item: CappedBudgetClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBudgetClaim]: ...


@dataclass
class MemoryCappedBudgetClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBudgetClaim]
    order: list[str]

    def find(self, code: str) -> CappedBudgetClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBudgetClaim) -> None:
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

    def list(self) -> list[CappedBudgetClaim]:
        out: list[CappedBudgetClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_budget_claim_store() -> CappedBudgetClaimStore:
    return MemoryCappedBudgetClaimStore(items={}, order=[])


@dataclass
class CachedCappedBudgetClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBudgetClaimStore
    entries: dict[str, CappedBudgetClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBudgetClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBudgetClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBudgetClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBudgetClaim]:
        return self.inner.list()


def new_cached_capped_budget_claim_store(
    inner: MemoryCappedBudgetClaimStore,
    ttl: int,
    clock: Clock,
) -> CappedBudgetClaimStore:
    return CachedCappedBudgetClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedBudgetClaimQuery:
    """Selects capped budget claims. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBudgetClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBudgetClaim]) -> list[CappedBudgetClaim]:
        matched: list[CappedBudgetClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_budget_claims(
    store: CappedBudgetClaimStore,
    query: CappedBudgetClaimQuery,
) -> list[CappedBudgetClaim]:
    return query.apply(store.list())


class CappedBudgetClaimStep(Protocol):
    """One step of the capped budget claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBudgetClaim, value: float) -> float: ...


@dataclass
class RoundingCappedBudgetClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedBudgetClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCappedBudgetClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedBudgetClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedBudgetClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBudgetClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedBudgetClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedBudgetClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedBudgetClaimAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CappedBudgetClaim, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CappedBudgetClaimEngine:
    """Runs the capped budget claim steps in order and keeps a trace of each."""

    steps: list[CappedBudgetClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedBudgetClaim) -> float:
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

    def evaluate_all(self, items: list[CappedBudgetClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_budget_claim_engine(flags: Registry) -> CappedBudgetClaimEngine:
    return CappedBudgetClaimEngine(
        steps=[RoundingCappedBudgetClaimAdjuster(step=1.0), PercentCappedBudgetClaimAdjuster(percent=20.5), TieredCappedBudgetClaimAdjuster(bounds=[285.0, 2475.0, 7436.0, 9878.0], rates=[1.01, 0.9, 0.81, 1.09]), FlaggedCappedBudgetClaimAdjuster(flags=flags, flag="capped-budget-claim-tiered", percent=-8.8), CappedBudgetClaimAmountOffsetAdjuster(weight=0.62)],
        trace=[],
        floor=1.4,
        ceiling=17298.3,
    )


def classify_capped_budget_claim(score: float) -> str:
    """Names the band a capped budget claim score falls in."""
    if score < 28.6:
        return "watch"
    if score < 45.1:
        return "critical"
    if score < 72.7:
        return "low"
    return "medium"


def capped_budget_claim_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_budget_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
