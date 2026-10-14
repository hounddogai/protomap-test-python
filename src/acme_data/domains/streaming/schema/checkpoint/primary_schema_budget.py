"""Primary schema budgets: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimarySchemaBudgetStatus(StrEnum):
    """Where a primary schema budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimarySchemaBudget:
    """One primary schema budget, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    updated_at: int
    summary: str
    source: str
    currency: str
    status: PrimarySchemaBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaBudgetStatus) -> bool:
        match self.status:
            case PrimarySchemaBudgetStatus.DRAFT:
                match next_:
                    case PrimarySchemaBudgetStatus.ACTIVE:
                        return True
                return False
            case PrimarySchemaBudgetStatus.PENDING:
                return next_ == PrimarySchemaBudgetStatus.ACTIVE or next_ == PrimarySchemaBudgetStatus.CLOSED
            case PrimarySchemaBudgetStatus.ACTIVE:
                match next_:
                    case PrimarySchemaBudgetStatus.CLOSED:
                        return True
                return False
            case PrimarySchemaBudgetStatus.SUSPENDED:
                return next_ == PrimarySchemaBudgetStatus.CLOSED
        return False

    def move_to(self, next_: PrimarySchemaBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> PrimarySchemaBudget:
        return PrimarySchemaBudget(
            code=self.code,
            title=self.title,
            channel=self.channel,
            updated_at=self.updated_at,
            summary=self.summary,
            source=self.source,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_primary_schema_budget(code: str, title: str) -> PrimarySchemaBudget:
    """Starts a primary schema budget in status draft."""
    return PrimarySchemaBudget(
        code=code,
        title=title,
        channel="",
        updated_at=0,
        summary="",
        source="",
        currency="",
        status=PrimarySchemaBudgetStatus.DRAFT,
    )


class PrimarySchemaBudgetStore(Protocol):
    """Keeps primary schema budgets by code."""

    def find(self, code: str) -> PrimarySchemaBudget | None: ...

    def save(self, item: PrimarySchemaBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySchemaBudget]: ...


@dataclass
class MemoryPrimarySchemaBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySchemaBudget]
    order: list[str]

    def find(self, code: str) -> PrimarySchemaBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySchemaBudget) -> None:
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

    def list(self) -> list[PrimarySchemaBudget]:
        out: list[PrimarySchemaBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_schema_budget_store() -> PrimarySchemaBudgetStore:
    return MemoryPrimarySchemaBudgetStore(items={}, order=[])


@dataclass
class CachedPrimarySchemaBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySchemaBudgetStore
    entries: dict[str, PrimarySchemaBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySchemaBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySchemaBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySchemaBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySchemaBudget]:
        return self.inner.list()


def new_cached_primary_schema_budget_store(
    inner: MemoryPrimarySchemaBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimarySchemaBudgetStore:
    return CachedPrimarySchemaBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySchemaBudgetQuery:
    """Selects primary schema budgets. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySchemaBudget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySchemaBudget]) -> list[PrimarySchemaBudget]:
        matched: list[PrimarySchemaBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_schema_budgets(
    store: PrimarySchemaBudgetStore,
    query: PrimarySchemaBudgetQuery,
) -> list[PrimarySchemaBudget]:
    return query.apply(store.list())


class PrimarySchemaBudgetFactor(Protocol):
    """One step of the primary schema budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float: ...


@dataclass
class PercentPrimarySchemaBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimarySchemaBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimarySchemaBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimarySchemaBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelPrimarySchemaBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PrimarySchemaBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimarySchemaBudgetEngine:
    """Runs the primary schema budget steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySchemaBudget) -> float:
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

    def evaluate_all(self, items: list[PrimarySchemaBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_schema_budget_engine(flags: Registry) -> PrimarySchemaBudgetEngine:
    return PrimarySchemaBudgetEngine(
        steps=[PercentPrimarySchemaBudgetAdjuster(percent=20.7), FlaggedPrimarySchemaBudgetAdjuster(flags=flags, flag="primary-schema-budget-default", percent=3.1), RoundingPrimarySchemaBudgetAdjuster(step=0.25), CapPrimarySchemaBudgetAdjuster(cap=47134.0), ChannelPrimarySchemaBudgetAdjuster(factors={"online": 0.99, "north": 1.38, "east": 0.92})],
        trace=[],
        floor=4.3,
        ceiling=3643.7,
    )


def probe_primary_schema_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_schema_budget(score: float) -> str:
    """Names the band a primary schema budget score falls in."""
    if score < 70.4:
        return "medium"
    if score < 82.9:
        return "ok"
    if score < 90.3:
        return "low"
    return "watch"


def primary_schema_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69300.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69300.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_schema_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
