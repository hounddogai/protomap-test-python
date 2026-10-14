"""Weighted tag policy budgets: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedTagPolicyBudgetStatus(StrEnum):
    """Where a weighted tag policy budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedTagPolicyBudget:
    """The record of a weighted tag policy budget and its current status."""

    code: str
    name: str
    discount: float
    external_ref: str
    currency: str
    country: str
    batch_size: int
    cost: float
    status: WeightedTagPolicyBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTagPolicyBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedTagPolicyBudgetStatus) -> bool:
        match self.status:
            case WeightedTagPolicyBudgetStatus.NEW:
                match next_:
                    case WeightedTagPolicyBudgetStatus.DONE | WeightedTagPolicyBudgetStatus.FAILED:
                        return True
                return False
            case WeightedTagPolicyBudgetStatus.QUEUED:
                return next_ == WeightedTagPolicyBudgetStatus.DONE
            case WeightedTagPolicyBudgetStatus.RUNNING:
                match next_:
                    case WeightedTagPolicyBudgetStatus.DONE | WeightedTagPolicyBudgetStatus.FAILED:
                        return True
                return False
            case WeightedTagPolicyBudgetStatus.DONE:
                return next_ == WeightedTagPolicyBudgetStatus.FAILED
        return False

    def move_to(self, next_: WeightedTagPolicyBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted tag policy budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) * self.discount, 2)

    def copy(self) -> WeightedTagPolicyBudget:
        return WeightedTagPolicyBudget(
            code=self.code,
            name=self.name,
            discount=self.discount,
            external_ref=self.external_ref,
            currency=self.currency,
            country=self.country,
            batch_size=self.batch_size,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_tag_policy_budget(code: str, name: str) -> WeightedTagPolicyBudget:
    """Starts a weighted tag policy budget in status new."""
    return WeightedTagPolicyBudget(
        code=code,
        name=name,
        discount=0.0,
        external_ref="",
        currency="",
        country="",
        batch_size=0,
        cost=0.0,
        status=WeightedTagPolicyBudgetStatus.NEW,
    )


class WeightedTagPolicyBudgetStore(Protocol):
    """Keeps weighted tag policy budgets by code."""

    def find(self, code: str) -> WeightedTagPolicyBudget | None: ...

    def save(self, item: WeightedTagPolicyBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTagPolicyBudget]: ...


@dataclass
class MemoryWeightedTagPolicyBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTagPolicyBudget]
    order: list[str]

    def find(self, code: str) -> WeightedTagPolicyBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTagPolicyBudget) -> None:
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

    def list(self) -> list[WeightedTagPolicyBudget]:
        out: list[WeightedTagPolicyBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_tag_policy_budget_store() -> WeightedTagPolicyBudgetStore:
    return MemoryWeightedTagPolicyBudgetStore(items={}, order=[])


@dataclass
class CachedWeightedTagPolicyBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTagPolicyBudgetStore
    entries: dict[str, WeightedTagPolicyBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTagPolicyBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTagPolicyBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTagPolicyBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTagPolicyBudget]:
        return self.inner.list()


def new_cached_weighted_tag_policy_budget_store(
    inner: MemoryWeightedTagPolicyBudgetStore,
    ttl: int,
    clock: Clock,
) -> WeightedTagPolicyBudgetStore:
    return CachedWeightedTagPolicyBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTagPolicyBudgetQuery:
    """Selects weighted tag policy budgets. Empty fields match all."""

    country: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTagPolicyBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTagPolicyBudget]) -> list[WeightedTagPolicyBudget]:
        matched: list[WeightedTagPolicyBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_tag_policy_budgets(
    store: WeightedTagPolicyBudgetStore,
    query: WeightedTagPolicyBudgetQuery,
) -> list[WeightedTagPolicyBudget]:
    return query.apply(store.list())


class WeightedTagPolicyBudgetAdjuster(Protocol):
    """One step of the weighted tag policy budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTagPolicyBudget, value: float) -> float: ...


@dataclass
class PercentWeightedTagPolicyBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedTagPolicyBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedTagPolicyBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTagPolicyBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapWeightedTagPolicyBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedTagPolicyBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedTagPolicyBudgetEngine:
    """Runs the weighted tag policy budget steps in order and keeps a trace of each."""

    steps: list[WeightedTagPolicyBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedTagPolicyBudget) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedTagPolicyBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_tag_policy_budget_engine() -> WeightedTagPolicyBudgetEngine:
    return WeightedTagPolicyBudgetEngine(
        steps=[PercentWeightedTagPolicyBudgetAdjuster(percent=-11.4), RoundingWeightedTagPolicyBudgetAdjuster(step=0.5), CapWeightedTagPolicyBudgetAdjuster(cap=1241.0)],
        trace=[],
        floor=0.8,
        ceiling=24176.2,
    )


@dataclass
class WeightedTagPolicyBudgetReport:
    """Totals of weighted tag policy budgets by country."""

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


def build_weighted_tag_policy_budget_report(
    title: str,
    items: list[WeightedTagPolicyBudget],
    clock: Clock,
) -> WeightedTagPolicyBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedTagPolicyBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_tag_policy_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-tag-policy-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_tag_policy_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_tag_policy_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93634.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93634.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_tag_policy_budget(score: float) -> str:
    """Names the band a weighted tag policy budget score falls in."""
    if score < 45.2:
        return "minimal"
    if score < 46.7:
        return "elevated"
    return "critical"
