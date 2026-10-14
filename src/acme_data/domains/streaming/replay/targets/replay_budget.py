"""Replay budgets: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ReplayBudgetStatus(StrEnum):
    """Where a replay budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ReplayBudget:
    """A replay budget as the replay team keeps it."""

    code: str
    title: str
    job_id: str
    external_ref: str
    batch_size: int
    active: bool
    channel: str
    discount: float
    score: float
    feature_name: str
    budget: float
    status: ReplayBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ReplayBudgetStatus) -> bool:
        match self.status:
            case ReplayBudgetStatus.PLANNED:
                return next_ == ReplayBudgetStatus.SCHEDULED
            case ReplayBudgetStatus.SCHEDULED:
                match next_:
                    case ReplayBudgetStatus.COMPLETED:
                        return True
                return False
            case ReplayBudgetStatus.IN_PROGRESS:
                return next_ == ReplayBudgetStatus.COMPLETED or next_ == ReplayBudgetStatus.CANCELLED
            case ReplayBudgetStatus.COMPLETED:
                return next_ == ReplayBudgetStatus.CANCELLED
        return False

    def move_to(self, next_: ReplayBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'replay budget'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.discount + float(self.batch_size), 2)

    def copy(self) -> ReplayBudget:
        return ReplayBudget(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            active=self.active,
            channel=self.channel,
            discount=self.discount,
            score=self.score,
            feature_name=self.feature_name,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_replay_budget(code: str, title: str) -> ReplayBudget:
    """Starts a replay budget in status planned."""
    return ReplayBudget(
        code=code,
        title=title,
        job_id="",
        external_ref="",
        batch_size=0,
        active=False,
        channel="",
        discount=0.0,
        score=0.0,
        feature_name="",
        budget=0.0,
        status=ReplayBudgetStatus.PLANNED,
    )


class ReplayBudgetStore(Protocol):
    """Keeps replay budgets by code."""

    def find(self, code: str) -> ReplayBudget | None: ...

    def save(self, item: ReplayBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayBudget]: ...


@dataclass
class MemoryReplayBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayBudget]
    order: list[str]

    def find(self, code: str) -> ReplayBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayBudget) -> None:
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

    def list(self) -> list[ReplayBudget]:
        out: list[ReplayBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_budget_store() -> ReplayBudgetStore:
    return MemoryReplayBudgetStore(items={}, order=[])


@dataclass
class CachedReplayBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayBudgetStore
    entries: dict[str, ReplayBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayBudget]:
        return self.inner.list()


def new_cached_replay_budget_store(inner: MemoryReplayBudgetStore, ttl: int, clock: Clock) -> ReplayBudgetStore:
    return CachedReplayBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayBudgetQuery:
    """Selects replay budgets. Empty fields match all."""

    channel: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayBudget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayBudget]) -> list[ReplayBudget]:
        matched: list[ReplayBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_budgets(store: ReplayBudgetStore, query: ReplayBudgetQuery) -> list[ReplayBudget]:
    return query.apply(store.list())


class ReplayBudgetFactor(Protocol):
    """One step of the replay budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayBudget, value: float) -> float: ...


@dataclass
class MinimumReplayBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentReplayBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedReplayBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelReplayBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ReplayBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayBudgetDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: ReplayBudget, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class ReplayBudgetEngine:
    """Runs the replay budget steps in order and keeps a trace of each."""

    steps: list[ReplayBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplayBudget) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_budget_engine(flags: Registry) -> ReplayBudgetEngine:
    return ReplayBudgetEngine(
        steps=[MinimumReplayBudgetAdjuster(minimum=39.6), PercentReplayBudgetAdjuster(percent=-15.5), FlaggedReplayBudgetAdjuster(flags=flags, flag="replay-budget-rolling", percent=1.4), ChannelReplayBudgetAdjuster(factors={"south": 1.3, "online": 0.95}), ReplayBudgetDiscountOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=0.3,
        ceiling=70725.6,
    )


def normalize_replay_budget_code(code: str) -> str:
    """Puts a replay budget code in its canonical RB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RB-"):
        return clean
    return f"RB-{clean.replace(' ', '-')}"


def replay_budget_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def replay_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76793.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76793.0:
            break
        spent += amount
        accepted += 1
    return accepted


def replay_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
